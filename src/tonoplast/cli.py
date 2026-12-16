"""Command-line interface for Tonoplast Community (`tonoplast serve`, `validate`, `audit`)."""

from __future__ import annotations

import argparse
from importlib.metadata import PackageNotFoundError, version as pkg_version
import json
import os
from pathlib import Path
import sys
import threading
from typing import Any, Dict, List, Sequence

import pandas as pd
import uvicorn

from tonoplast.engine import TonoplastClient, get_shared_client
from tonoplast.engine.domain_config import WorkspaceConfig, parse_bool_env
from tonoplast.ingestion.loader import (
    TABLE_SCHEMAS,
    load_tabular_file,
    validate_and_prepare_table,
)

SUPPORTED_TABULAR_SUFFIXES = (".csv", ".xlsx", ".xlsm", ".xls")


class _ThreadedUvicornServer(uvicorn.Server):
    """Uvicorn server variant safe to run inside a background daemon thread."""

    def install_signal_handlers(self) -> None:
        return None


def _resolve_package_version() -> str:
    try:
        return pkg_version("tonoplast")
    except PackageNotFoundError:
        return "0.3.7"


def serve_stack(
    *,
    data_dir: str | None = None,
    db_path: str | None = None,
    host: str | None = None,
    api_port: int | None = None,
    ui_port: str | int | None = None,
    demo_mode: bool | None = None,
    enable_api: bool = True,
) -> int:
    """Bootstrap DuckDB and run the unified FastAPI + React Cockpit server."""
    del enable_api  # Retained for CLI flag compatibility; SPA and REST API share one FastAPI host.

    resolved_dir = data_dir or os.getenv("DATA_OUTPUT_DIR", "data/raw")
    resolved_db = db_path or os.getenv("TONOPLAST_DB_PATH", "data/tonoplast_db.duckdb")
    resolved_host = host or os.getenv("TONOPLAST_HOST", "0.0.0.0")
    fallback_port = int(ui_port) if ui_port is not None else int(os.getenv("TONOPLAST_API_PORT", "8000"))
    resolved_port = int(api_port if api_port is not None else fallback_port)

    os.environ["DATA_OUTPUT_DIR"] = resolved_dir
    os.environ["TONOPLAST_DB_PATH"] = resolved_db
    if demo_mode is not None:
        os.environ["TONOPLAST_DEMO_MODE"] = "true" if demo_mode else "false"

    client = get_shared_client(
        data_dir=resolved_dir,
        db_path=resolved_db,
        demo_mode=demo_mode,
    )
    mode, ms = client.bootstrap_schema_and_data()
    print(
        f"[Tonoplast Boot] Ready ({mode}, demo_mode={client.demo_mode}) "
        f"in {ms:.2f} ms. Schema: {client.sql_schema}"
    )

    try:
        print(f"[Tonoplast Boot] Cockpit UI + REST API ready on http://{resolved_host}:{resolved_port} (Swagger: /docs)")
        uvicorn.run(
            "tonoplast.api.server:app",
            host=resolved_host,
            port=resolved_port,
            log_level="info",
        )
        return 0
    finally:
        client.close()


def _infer_table_from_filename(file_path: Path) -> str | None:
    stem_upper = file_path.stem.strip().upper()
    if stem_upper in TABLE_SCHEMAS:
        return stem_upper
    return None


def _collect_validation_targets(target: Path, table: str | None) -> List[tuple[Path, str]]:
    if target.is_file():
        resolved_table = table.upper() if table else _infer_table_from_filename(target)
        if not resolved_table or resolved_table not in TABLE_SCHEMAS:
            supported = ", ".join(sorted(TABLE_SCHEMAS.keys()))
            raise ValueError(
                f"Cannot infer target table from '{target.name}'. Pass --table with one of: {supported}"
            )
        return [(target, resolved_table)]

    if not target.is_dir():
        raise FileNotFoundError(f"Path not found: {target}")

    pairs: List[tuple[Path, str]] = []
    for entry in sorted(target.iterdir()):
        if not entry.is_file() or entry.suffix.lower() not in SUPPORTED_TABULAR_SUFFIXES:
            continue
        inferred = _infer_table_from_filename(entry)
        if not inferred:
            continue
        if table and inferred != table.upper():
            continue
        pairs.append((entry, inferred))
    return pairs


def run_validate(target_path: str, table: str | None = None, as_json: bool = False) -> int:
    """Validate one spreadsheet file or a directory of canonical table files."""
    target = Path(target_path)
    try:
        targets = _collect_validation_targets(target, table=table)
    except (FileNotFoundError, ValueError) as exc:
        print(f"[Tonoplast Validate] Error: {exc}", file=sys.stderr)
        return 2

    if not targets:
        print(
            f"[Tonoplast Validate] No recognized table files found in '{target}'.",
            file=sys.stderr,
        )
        return 1

    results: List[Dict[str, Any]] = []
    has_failure = False
    for file_path, table_name in targets:
        try:
            raw_df = load_tabular_file(file_path)
            report = validate_and_prepare_table(raw_df, table_name)
            entry_ok = not report.missing_required
            if not entry_ok:
                has_failure = True
            results.append(
                {
                    "file": str(file_path),
                    "table": report.table_name,
                    "ok": entry_ok,
                    "rows_loaded": report.rows_loaded,
                    "mapped_columns": report.mapped_columns,
                    "missing_required": report.missing_required,
                    "warnings": report.warnings,
                }
            )
        except Exception as exc:
            has_failure = True
            results.append(
                {
                    "file": str(file_path),
                    "table": table_name,
                    "ok": False,
                    "rows_loaded": 0,
                    "mapped_columns": {},
                    "missing_required": [],
                    "warnings": [str(exc)],
                }
            )

    if as_json:
        print(json.dumps({"ok": not has_failure, "results": results}, indent=2))
    else:
        for item in results:
            status = "PASS" if item["ok"] else "FAIL"
            print(f"[{status}] {item['file']} -> {item['table']} ({item['rows_loaded']} row(s))")
            if item["mapped_columns"]:
                print(f"  Mapped: {item['mapped_columns']}")
            if item["missing_required"]:
                print(f"  Missing required: {', '.join(item['missing_required'])}")
            for warn in item["warnings"]:
                print(f"  Warning: {warn}")

    return 1 if has_failure else 0


def run_audit(
    *,
    input_dir: str,
    out_path: str,
    db_path: str = ":memory:",
    demo_mode: bool = False,
    as_json: bool = False,
) -> int:
    """Execute the headless DuckDB reconciliation pipeline and export the 6-sheet workbook."""
    data_path = Path(input_dir)
    if not demo_mode and not data_path.exists():
        print(
            f"[Tonoplast Audit] Error: input directory not found: '{data_path}'. "
            "Pass --demo to run on synthetic manufacturing data.",
            file=sys.stderr,
        )
        return 2

    client = TonoplastClient(
        data_dir=str(data_path),
        db_path=db_path,
        demo_mode=demo_mode,
    )
    try:
        mode, boot_ms = client.bootstrap_schema_and_data()
        marts = client.compute_analytical_marts()
        workbook_bytes = client.export_reconciliation_workbook()

        output_file = Path(out_path)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(workbook_bytes)

        telemetry = marts.get("telemetry", {}) or {}
        counts = telemetry.get("table_row_counts", {}) or {}
        triage_df = marts.get("triage_queue")
        bom_df = marts.get("bom_risk_mart")
        roi = marts.get("financial_roi_mart", {}) or {}
        ap_summary = marts.get("ap_summary", {}) or {}

        action_verdicts = {
            "UNMATCHED_PO",
            "SKU_REVIEW_REQUIRED",
            "INVALID_OR_MISSING_ETA",
            "CRITICAL_SHORT_SHIPMENT_EXPOSED",
            "SHORT_AGAINST_PO",
        }
        flagged_lines = (
            int(triage_df["operational_verdict"].isin(action_verdicts).sum())
            if triage_df is not None and len(triage_df) > 0 and "operational_verdict" in triage_df.columns
            else 0
        )
        critical_shortages = (
            int((pd.to_numeric(bom_df["true_net_deficit_qty"], errors="coerce").fillna(0.0) > 0).sum())
            if bom_df is not None and len(bom_df) > 0 and "true_net_deficit_qty" in bom_df.columns
            else 0
        )

        payload = {
            "output": str(output_file),
            "mode": mode,
            "demo_mode": client.demo_mode,
            "boot_ms": round(float(boot_ms), 2),
            "query_ms": round(float(telemetry.get("latency_ms", 0.0)), 2),
            "asn_lines": int(counts.get("ASN_LINES_RAW", 0)),
            "po_lines": int(counts.get("PURCHASE_ORDER_LINES", 0)),
            "flagged_dispatch_lines": flagged_lines,
            "critical_shortage_lines": critical_shortages,
            "net_exposure": round(float(roi.get("net_exposure", 0.0) or 0.0), 2),
            "ap_flagged_lines": int(ap_summary.get("flagged_invoice_count", 0)),
            "ap_disputed_cash": round(float(ap_summary.get("disputed_cash_amount", 0.0) or 0.0), 2),
        }

        if as_json:
            print(json.dumps(payload, indent=2))
        else:
            ws = WorkspaceConfig.from_env()
            print(
                f"[Tonoplast Audit] Exported '{payload['output']}' ({payload['mode']}, "
                f"boot={payload['boot_ms']} ms, query={payload['query_ms']} ms)"
            )
            print(
                f"  Records: {payload['asn_lines']} ASNs, {payload['po_lines']} POs | "
                f"Flagged dispatches: {payload['flagged_dispatch_lines']} | "
                f"BOM deficits: {payload['critical_shortage_lines']} | "
                f"Net exposure: {ws.currency_symbol} {payload['net_exposure']:,.2f} | "
                f"AP cash blocked: {ws.currency_symbol} {payload['ap_disputed_cash']:,.2f}"
            )
        return 0
    finally:
        client.close()


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level Tonoplast CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tonoplast",
        description="Tonoplast supply chain reconciliation & shortage-risk CLI.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {_resolve_package_version()}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    serve_p = subparsers.add_parser(
        "serve",
        help="Start unified FastAPI Cockpit UI + REST API server.",
    )
    serve_p.add_argument("--data-dir", default=None, help="CSV/XLSX workspace directory (default: data/raw).")
    serve_p.add_argument("--db-path", default=None, help="DuckDB path or :memory: (default: data/tonoplast_db.duckdb).")
    serve_p.add_argument("--host", default=None, help="Bind host (default: 0.0.0.0).")
    serve_p.add_argument("--api-port", type=int, default=None, help="Server HTTP port (default: 8000).")
    serve_p.add_argument("--ui-port", type=int, default=None, help="Alias for --api-port (default: 8000).")
    serve_p.add_argument(
        "--demo",
        action="store_true",
        help="Seed anonymized synthetic plant data if workspace is empty.",
    )
    serve_p.add_argument(
        "--no-api",
        action="store_true",
        help="Deprecated compatibility flag (UI and REST API share one FastAPI host).",
    )

    val_p = subparsers.add_parser(
        "validate",
        help="Validate CSV/XLSX files against Tonoplast canonical schemas.",
    )
    val_p.add_argument("path", help="Spreadsheet file (.csv/.xlsx) or directory of canonical table files.")
    val_p.add_argument(
        "--table",
        choices=sorted(TABLE_SCHEMAS.keys()),
        default=None,
        help="Target canonical table name (required if file stem does not match a table name).",
    )
    val_p.add_argument("--json", action="store_true", help="Emit structured JSON validation output.")

    audit_p = subparsers.add_parser(
        "audit",
        help="Run headless DuckDB reconciliation and export the 6-sheet Excel pack.",
    )
    audit_p.add_argument(
        "--input-dir",
        default=os.getenv("DATA_OUTPUT_DIR", "data/raw"),
        help="Directory holding workspace CSV files (default: data/raw).",
    )
    audit_p.add_argument(
        "--out",
        default="tonoplast_reconciliation_pack.xlsx",
        help="Output .xlsx workbook path (default: tonoplast_reconciliation_pack.xlsx).",
    )
    audit_p.add_argument(
        "--db-path",
        default=":memory:",
        help="DuckDB catalog path for audit execution (default: :memory:).",
    )
    audit_p.add_argument(
        "--demo",
        action="store_true",
        help="Generate and audit synthetic plant data when evaluating without local CSVs.",
    )
    audit_p.add_argument("--json", action="store_true", help="Emit structured JSON summary.")

    desktop_p = subparsers.add_parser(
        "desktop",
        help="Launch Tonoplast as a persistent local desktop app.",
    )
    desktop_p.add_argument(
        "--workspace",
        default=None,
        help="Plant workspace name or slug in OS user data directory.",
    )
    desktop_p.add_argument(
        "--demo",
        action="store_true",
        help="Seed synthetic sample data if the workspace is empty.",
    )
    desktop_p.add_argument(
        "--browser",
        action="store_true",
        help="Open UI in your default browser instead of native webview window.",
    )
    desktop_p.add_argument(
        "--no-api",
        action="store_true",
        help="Run UI without the local FastAPI server thread.",
    )
    desktop_p.add_argument("--api-port", type=int, default=None, help="Bind specific API port.")
    desktop_p.add_argument("--ui-port", type=int, default=None, help="Bind specific UI port.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point registered as the `tonoplast` console script."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "serve":
        demo_flag = True if args.demo else None
        if demo_flag is None and os.getenv("TONOPLAST_DEMO_MODE") is not None:
            demo_flag = parse_bool_env(os.getenv("TONOPLAST_DEMO_MODE"), default=False)
        return serve_stack(
            data_dir=args.data_dir,
            db_path=args.db_path,
            host=args.host,
            api_port=args.api_port,
            ui_port=args.ui_port,
            demo_mode=demo_flag,
            enable_api=not args.no_api,
        )

    if args.command == "validate":
        return run_validate(args.path, table=args.table, as_json=args.json)

    if args.command == "audit":
        return run_audit(
            input_dir=args.input_dir,
            out_path=args.out,
            db_path=args.db_path,
            demo_mode=args.demo,
            as_json=args.json,
        )

    if args.command == "desktop":
        from tonoplast.desktop.launcher import launch_desktop

        return launch_desktop(
            workspace=args.workspace,
            demo_mode=args.demo,
            browser_only=args.browser,
            enable_api=not args.no_api,
            api_port=args.api_port,
            ui_port=args.ui_port,
        )

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
