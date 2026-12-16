"""Automated tests for the Tonoplast CLI (`tonoplast serve`, `validate`, `audit`)."""

from __future__ import annotations

import json
from pathlib import Path
import openpyxl
import pytest

from tonoplast.cli import main
from tonoplast.engine import reset_shared_clients


def test_cli_version_outputs_package_name(capsys) -> None:
    """`tonoplast --version` exits 0 and prints the package name and version."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "tonoplast" in captured.out.lower()


def test_cli_validate_file_and_directory(tmp_path, capsys) -> None:
    """`tonoplast validate` validates canonical CSVs cleanly and flags missing columns."""
    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    asn_csv = valid_dir / "asn_lines_raw.csv"
    asn_csv.write_text(
        "po_number,supplier_sku,qty,uom\n"
        "PO-DEMO-100,SKU-DEMO-1,50,EA\n",
        encoding="utf-8",
    )

    rc_file = main(["validate", str(asn_csv), "--json"])
    assert rc_file == 0
    file_payload = json.loads(capsys.readouterr().out)
    assert file_payload["ok"] is True
    assert file_payload["results"][0]["table"] == "ASN_LINES_RAW"
    assert file_payload["results"][0]["rows_loaded"] == 1

    rc_dir = main(["validate", str(valid_dir)])
    assert rc_dir == 0
    assert "[PASS]" in capsys.readouterr().out

    bad_csv = tmp_path / "bad_export.csv"
    bad_csv.write_text("supplier_id,unit_price\nSUP-1,10.0\n", encoding="utf-8")
    rc_bad = main(["validate", str(bad_csv), "--table", "PURCHASE_ORDER_LINES", "--json"])
    assert rc_bad == 1
    bad_payload = json.loads(capsys.readouterr().out)
    assert bad_payload["ok"] is False
    assert "po_number" in bad_payload["results"][0]["missing_required"]

    rc_unknown = main(["validate", str(bad_csv)])
    assert rc_unknown == 2

    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    assert main(["validate", str(empty_dir)]) == 1


def test_cli_audit_demo_exports_five_sheet_workbook(tmp_path, capsys) -> None:
    """`tonoplast audit --demo` runs the DuckDB pipeline and outputs the 6-sheet workbook."""
    demo_dir = tmp_path / "demo_raw"
    out_xlsx = tmp_path / "exports" / "pack.xlsx"

    rc = main(
        [
            "audit",
            "--demo",
            "--input-dir",
            str(demo_dir),
            "--out",
            str(out_xlsx),
            "--json",
        ]
    )
    assert rc == 0
    assert out_xlsx.exists()

    summary = json.loads(capsys.readouterr().out)
    assert summary["demo_mode"] is True
    assert summary["asn_lines"] > 0
    assert summary["po_lines"] > 0
    assert summary["flagged_dispatch_lines"] > 0
    assert summary["critical_shortage_lines"] > 0
    assert summary["ap_flagged_lines"] > 0
    assert summary["ap_disputed_cash"] > 0

    wb = openpyxl.load_workbook(out_xlsx, read_only=True)
    try:
        assert wb.sheetnames == [
            "Executive_Summary",
            "ASN_Reconciliation",
            "True_ATP_&_Phantom_Stock",
            "BOM_Starvation_Risks",
            "AP_3Way_Reconciliation",
            "SHA256_Audit_Ledger",
        ]
    finally:
        wb.close()

    missing_rc = main(["audit", "--input-dir", str(tmp_path / "missing"), "--out", str(out_xlsx)])
    assert missing_rc == 2


def test_cli_serve_invokes_uvicorn_with_spa_app(tmp_path, monkeypatch) -> None:
    """`tonoplast serve` bootstraps DuckDB and launches unified Uvicorn FastAPI + SPA host."""
    import uvicorn

    recorded: dict = {}

    def fake_uvicorn_run(app_target: str, *, host: str, port: int, log_level: str) -> None:
        recorded["app_target"] = app_target
        recorded["host"] = host
        recorded["port"] = port
        recorded["log_level"] = log_level

    monkeypatch.setattr(uvicorn, "run", fake_uvicorn_run)
    reset_shared_clients()
    try:
        rc = main(
            [
                "serve",
                "--demo",
                "--data-dir",
                str(tmp_path),
                "--db-path",
                ":memory:",
                "--host",
                "127.0.0.1",
                "--api-port",
                "8599",
            ]
        )
        assert rc == 0
        assert recorded["app_target"] == "tonoplast.api.server:app"
        assert recorded["host"] == "127.0.0.1"
        assert recorded["port"] == 8599
    finally:
        reset_shared_clients()
