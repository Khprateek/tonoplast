"""
Tonoplast Community REST API (FastAPI + OpenAPI/Swagger + Embedded SPA Host).

Provides HTTP/JSON endpoints for inbound ASN harmonization, CSV/Excel ingestion,
True ATP inventory reconciliation, multi-level BOM starvation risk, what-if
simulations, planner override commits/rollbacks, read-only SQL inspection, and
audit verification.
"""

from __future__ import annotations

import hmac
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import pandas as pd
from pydantic import BaseModel, Field

from tonoplast.desktop.updater import (
    check_for_desktop_update,
    download_and_launch_update,
    get_current_version,
)
from tonoplast.desktop.workspaces import (
    create_workspace,
    get_active_workspace_slug,
    list_workspaces,
    set_active_workspace_slug,
)
from tonoplast.engine import DatabaseWriteError, TonoplastClient, get_shared_client, reset_shared_clients
from tonoplast.engine.domain_config import WorkspaceConfig, parse_bool_env
from tonoplast.engine.harmonizer import (
    normalize_uom_quantity,
    parse_asn_date,
    resolve_supplier_sku,
)
from tonoplast.engine.paths import resolve_web_dist_dir
from tonoplast.ingestion import (
    STOCK_BUCKET_MODES,
    TABLE_DESCRIPTIONS,
    TABLE_SCHEMAS,
    TEMPLATE_TABLE_ORDER,
    export_all_templates_xlsx,
    export_table_template,
    get_all_canonical_columns,
    list_excel_sheets,
    load_tabular_file,
    normalize_stock_bucket_mode,
    parse_mapping_profile,
    suggest_column_mapping,
    validate_and_prepare_table,
)

_DEFAULT_MAX_UPLOAD_MB = 25.0
_READONLY_SQL_RE = re.compile(r"^\s*(SELECT|WITH|DESCRIBE|SHOW|EXPLAIN)\b", re.IGNORECASE)
_WRITE_SQL_KEYWORDS_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|COPY|PRAGMA|SET)\b",
    re.IGNORECASE,
)


def _strip_sql_literals_and_comments(sql: str) -> str | None:
    sql = sql.replace("\r\n", "\n").replace("\r", "\n")
    chars: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "$":
            if i + 1 < n and sql[i + 1] == "$":
                tag = "$$"
                close = sql.find(tag, i + 2)
                if close == -1:
                    return None
                chars.append(" ")
                i = close + len(tag)
                continue
            if i + 1 < n and (sql[i + 1].isalpha() or sql[i + 1] == "_"):
                tag_end = i + 2
                while tag_end < n and (sql[tag_end].isalnum() or sql[tag_end] == "_"):
                    tag_end += 1
                if tag_end < n and sql[tag_end] == "$":
                    tag = sql[i:tag_end + 1]
                    close = sql.find(tag, tag_end + 1)
                    if close == -1:
                        return None
                    chars.append(" ")
                    i = close + len(tag)
                    continue
        if ch in ("'", '"', "`"):
            quote = ch
            escape_backslash = (
                quote == "'"
                and i > 0
                and sql[i - 1] in ("E", "e")
                and (i == 1 or not (sql[i - 2].isalnum() or sql[i - 2] == "_"))
            )
            i += 1
            closed = False
            while i < n:
                if escape_backslash and sql[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                return None
            chars.append(" ")
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            if i < n:
                i += 1
            chars.append(" ")
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            closed = False
            while i < n:
                if sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                    i += 2
                    closed = True
                    break
                i += 1
            if not closed:
                return None
            chars.append(" ")
        else:
            chars.append(ch)
            i += 1
    return "".join(chars)


def _is_readonly_sql(query: str) -> bool:
    stripped = (query or "").strip().rstrip(";")
    if not stripped:
        return False
    sanitized = _strip_sql_literals_and_comments(stripped)
    if sanitized is None:
        return False
    if len([segment for segment in sanitized.split(";") if segment.strip()]) > 1:
        return False
    if not _READONLY_SQL_RE.match(sanitized):
        return False
    if _WRITE_SQL_KEYWORDS_RE.search(sanitized):
        return False
    return True


def _resolve_max_upload_bytes(max_upload_mb: float | None = None) -> tuple[int, float]:
    if max_upload_mb is not None:
        mb = float(max_upload_mb)
    else:
        raw = os.getenv("TONOPLAST_MAX_UPLOAD_MB", str(_DEFAULT_MAX_UPLOAD_MB)).strip()
        try:
            mb = float(raw) if raw else _DEFAULT_MAX_UPLOAD_MB
        except ValueError:
            mb = _DEFAULT_MAX_UPLOAD_MB
    mb = max(0.0001, mb)
    return max(1, int(mb * 1024 * 1024)), mb


def _extract_api_key(request: Request) -> str:
    header_key = (request.headers.get("X-API-Key") or "").strip()
    if header_key:
        return header_key
    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


async def _read_bounded_upload(file: UploadFile, max_bytes: int, max_mb: float) -> bytes:
    chunks: List[bytes] = []
    total = 0
    chunk_size = min(1024 * 1024, max(1024, max_bytes + 1))
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file exceeds maximum allowed size ({max_mb:g} MB).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _pick_default_sheet(sheets: List[str], target_table: str) -> str | int:
    if not sheets:
        return 0
    target_lower = target_table.strip().lower()
    for name in sheets:
        if name.strip().lower() == target_lower:
            return name
    for name in sheets:
        if not name.strip().upper().startswith("00_UPLOAD_GUIDE"):
            return name
    return sheets[0]


def _extract_sample_values(df: pd.DataFrame, limit: int = 2) -> Dict[str, str]:
    samples: Dict[str, str] = {}
    for col in df.columns:
        values: List[str] = []
        for raw_val in df[col].tolist():
            if raw_val is None or pd.isna(raw_val):
                continue
            text = str(raw_val).strip()
            if not text or text.lower() in {"nan", "none", "nat"}:
                continue
            values.append(text[:36])
            if len(values) >= limit:
                break
        samples[str(col)] = f"e.g. {', '.join(values)}" if values else "(blank values)"
    return samples


class SimulationRequest(BaseModel):
    transit_delay_days: int = Field(0, ge=0, le=30)
    quarantine_defect_pct: float = Field(0.0, ge=0.0, le=1.0)
    demand_surge_multiplier: float = Field(1.0, ge=0.5, le=5.0)


class OverrideRequest(BaseModel):
    asn_line_id: str
    resolved_part_num: str
    normalized_qty: float = Field(..., ge=0.0)
    normalized_uom: str = "EA"
    normalized_eta_date: str
    action: str = "PLANNER_APPROVED_EXPEDITE"
    user: str = "api_operator"


class HarmonizeCheckRequest(BaseModel):
    raw_sku: str
    po_part_num: Optional[str] = None
    raw_qty: float = 1.0
    raw_uom: str = "EA"
    target_uom: str = "EA"
    pack_size_ea: float = 1.0
    unit_weight_kg: float = 1.0
    raw_eta_date: str = ""
    supplier_date_fmt: str = "YYYY-MM-DD"


class SqlQueryRequest(BaseModel):
    query: str
    limit: int = Field(250, ge=1, le=500)


class WorkspaceSwitchRequest(BaseModel):
    workspace: str
    create: bool = False


def _df_records(df: Any) -> List[Dict[str, Any]]:
    if df is None or len(df) == 0:
        return []
    clean = df.copy()
    for col in clean.columns:
        if "datetime" in str(clean[col].dtype) or "date" in col:
            clean[col] = clean[col].astype(str)
    return clean.where(clean.notna(), None).to_dict(orient="records")


def create_app(
    data_dir: str | None = None,
    db_path: str | None = None,
    demo_mode: bool | None = None,
    shared: bool | None = None,
    api_key: str | None = None,
    max_upload_mb: float | None = None,
) -> FastAPI:
    api = FastAPI(
        title="Tonoplast Supply Chain API",
        description=(
            "Open-source inbound supplier reconciliation, SKU/UOM harmonization, "
            "True ATP inventory, and BOM shortage-risk API."
        ),
        version="0.3.3",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    cors_raw = os.getenv("TONOPLAST_CORS_ORIGINS", "").strip()
    if cors_raw:
        origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
        if origins:
            api.add_middleware(
                CORSMiddleware,
                allow_origins=origins,
                allow_credentials=("*" not in origins),
                allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                allow_headers=["Authorization", "Content-Type", "X-API-Key"],
            )

    resolved_dir = data_dir or os.getenv("DATA_OUTPUT_DIR", "data/raw")
    resolved_db = db_path if db_path is not None else os.getenv("TONOPLAST_DB_PATH", ":memory:")
    use_shared = (
        shared
        if shared is not None
        else ((data_dir is None and db_path is None) or resolved_db != ":memory:")
    )
    if use_shared:
        initial_client = get_shared_client(data_dir=resolved_dir, db_path=resolved_db, demo_mode=demo_mode)
    else:
        initial_client = TonoplastClient(data_dir=resolved_dir, db_path=resolved_db, demo_mode=demo_mode)
    api.state.client = initial_client

    def active_client() -> TonoplastClient:
        return api.state.client

    configured_api_key = (api_key if api_key is not None else os.getenv("TONOPLAST_API_KEY", "")).strip()
    max_upload_bytes, resolved_upload_mb = _resolve_max_upload_bytes(max_upload_mb)

    def verify_api_key(request: Request) -> None:
        if not configured_api_key:
            return
        provided = _extract_api_key(request)
        if not provided or not hmac.compare_digest(provided, configured_api_key):
            raise HTTPException(
                status_code=401,
                detail="Invalid or missing API key.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    def require_write_access() -> None:
        c = active_client()
        tenant = c.plugins.auth_provider.current_tenant()
        if not c.plugins.auth_provider.can_approve_override(tenant):
            raise HTTPException(
                status_code=403,
                detail=f"User '{tenant.user_id}' lacks write permission for workspace mutations.",
            )

    @api.get("/health", tags=["System"])
    def health() -> Dict[str, Any]:
        c = active_client()
        c._ensure_ready()
        return {
            "status": "ok",
            "engine_mode": c.mode,
            "schema": c.schema,
            "session_id": c.session_id,
            "demo_mode": c.demo_mode,
            "state_version": c.state_version,
            "db_path": c.db_path,
            "api_key_enabled": bool(configured_api_key),
            "max_upload_mb": resolved_upload_mb,
            "discovered_plugins": list(c.plugins.discovered_plugins),
            "connectors": sorted(c.plugins.connectors.keys()),
        }

    v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(verify_api_key)])

    @v1.get("/workspace/config", tags=["System"])
    def get_workspace_config() -> Dict[str, Any]:
        c = active_client()
        c._ensure_ready()
        ws = WorkspaceConfig.from_env()
        desktop_mode = parse_bool_env(os.getenv("TONOPLAST_DESKTOP_MODE"), default=False)
        workspaces_list = (
            [
                {
                    "slug": item.slug,
                    "display_name": item.display_name,
                    "raw_dir": str(item.raw_dir),
                    "db_path": str(item.db_path),
                }
                for item in list_workspaces()
            ]
            if desktop_mode
            else []
        )
        return {
            "facility_name": ws.facility_name,
            "planner_role": ws.planner_role,
            "currency_code": ws.currency_code,
            "currency_symbol": ws.currency_symbol,
            "timezone": ws.timezone,
            "number_format": ws.number_format,
            "planning_horizon_hours": ws.planning_horizon_hours,
            "demo_mode": c.demo_mode,
            "db_path": c.db_path,
            "schema": c.sql_schema,
            "desktop_mode": desktop_mode,
            "app_version": get_current_version(),
            "active_workspace_slug": get_active_workspace_slug() if desktop_mode else None,
            "workspaces": workspaces_list,
        }

    @v1.get("/desktop/update-check", tags=["System"])
    def desktop_update_check() -> Dict[str, Any]:
        return check_for_desktop_update()

    @v1.post("/desktop/update-apply", tags=["System"])
    def desktop_update_apply(_: None = Depends(require_write_access)) -> Dict[str, Any]:
        if not parse_bool_env(os.getenv("TONOPLAST_DESKTOP_MODE"), default=False):
            raise HTTPException(
                status_code=400,
                detail="In-app desktop updates are only available in Tonoplast Desktop mode.",
            )
        try:
            return download_and_launch_update()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @v1.post("/workspace/switch", tags=["System"])
    def switch_workspace(
        req: WorkspaceSwitchRequest,
        _: None = Depends(require_write_access),
    ) -> Dict[str, Any]:
        name = (req.workspace or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="Workspace name must not be empty.")
        if req.create:
            target = create_workspace(name)
        else:
            existing = {w.slug: w for w in list_workspaces()}
            from tonoplast.desktop.workspaces import sanitize_workspace_slug

            slug = sanitize_workspace_slug(name)
            if slug not in existing:
                raise HTTPException(status_code=404, detail=f"Workspace '{name}' not found.")
            target = existing[slug]

        set_active_workspace_slug(target.slug)
        os.environ["DATA_OUTPUT_DIR"] = str(target.raw_dir)
        os.environ["TONOPLAST_DB_PATH"] = str(target.db_path)
        os.environ["TONOPLAST_FACILITY_NAME"] = target.display_name
        os.environ["TONOPLAST_DEMO_MODE"] = "false"
        reset_shared_clients()
        new_client = get_shared_client(
            data_dir=str(target.raw_dir),
            db_path=str(target.db_path),
            demo_mode=False,
        )
        new_client.bootstrap_schema_and_data()
        api.state.client = new_client
        return {
            "status": "switched",
            "slug": target.slug,
            "display_name": target.display_name,
            "db_path": str(target.db_path),
            "state_version": new_client.state_version,
        }

    @v1.get("/schemas", tags=["Ingestion"])
    def get_schemas_metadata() -> Dict[str, Any]:
        c = active_client()
        schema_name = c.sql_schema
        tables = []
        for t in TEMPLATE_TABLE_ORDER:
            spec = TABLE_SCHEMAS[t]
            tables.append(
                {
                    "table_name": t,
                    "description": TABLE_DESCRIPTIONS.get(t, ""),
                    "required_columns": list(spec["required"]),
                    "all_columns": get_all_canonical_columns(t),
                    "optional_columns": [col for col in get_all_canonical_columns(t) if col not in spec["required"]],
                }
            )
        return {
            "schema": schema_name,
            "stock_bucket_modes": STOCK_BUCKET_MODES,
            "tables": tables,
            "views": [
                f"{schema_name}.vw_triage_dispatch_queue",
                f"{schema_name}.vw_ap_three_way_reconciliation",
                f"{schema_name}.vw_inventory_true_atp",
                f"{schema_name}.vw_bom_line_starvation_risk",
                f"{schema_name}.vw_exposure_summary",
            ],
        }

    @v1.get("/summary", tags=["Analytics"])
    def get_summary() -> Dict[str, Any]:
        c = active_client()
        marts = c.compute_analytical_marts()
        bom_df = marts.get("bom_risk_mart")
        inv_df = marts.get("inventory_mart")
        sched_df = c.tables.get("PRODUCTION_SCHEDULES")

        total_lines = (
            int(bom_df["assembly_line_id"].nunique())
            if bom_df is not None and len(bom_df) > 0 and "assembly_line_id" in bom_df.columns
            else (int(len(sched_df)) if sched_df is not None else 0)
        )
        critical_lines = (
            int((pd.to_numeric(bom_df["true_net_deficit_qty"], errors="coerce").fillna(0.0) > 0).sum())
            if bom_df is not None and len(bom_df) > 0 and "true_net_deficit_qty" in bom_df.columns
            else 0
        )
        phantom_units = (
            float(pd.to_numeric(inv_df["phantom_inventory_qty"], errors="coerce").fillna(0.0).sum())
            if inv_df is not None and len(inv_df) > 0 and "phantom_inventory_qty" in inv_df.columns
            else 0.0
        )
        phantom_value = (
            float(pd.to_numeric(inv_df["phantom_inventory_value"], errors="coerce").fillna(0.0).sum())
            if inv_df is not None and len(inv_df) > 0 and "phantom_inventory_value" in inv_df.columns
            else 0.0
        )

        return {
            "engine_mode": marts["engine_mode"],
            "compute_source": marts["compute_source"],
            "query_latency_ms": marts["query_latency_ms"],
            "exposure_summary": marts["financial_roi_mart"],
            "workspace_metrics": {
                "total_production_lines": total_lines,
                "critical_shortage_lines": critical_lines,
                "phantom_inventory_units": phantom_units,
                "phantom_inventory_value": phantom_value,
            },
            "ap_summary": marts.get("ap_summary", {}),
            "telemetry": marts["telemetry"],
        }

    @v1.get("/triage", tags=["Triage"])
    def get_triage_queue(
        verdict: Optional[str] = Query(None, description="Filter by operational_verdict"),
        limit: int = Query(100, ge=1, le=5000),
    ) -> Dict[str, Any]:
        marts = active_client().compute_analytical_marts()
        df = marts["triage_queue"]
        if verdict:
            df = df[df["operational_verdict"] == verdict]
        return {
            "count": len(df),
            "items": _df_records(df.head(limit)),
        }

    @v1.get("/inventory", tags=["Inventory"])
    def get_inventory_atp() -> Dict[str, Any]:
        marts = active_client().compute_analytical_marts()
        df = marts["inventory_mart"]
        return {
            "count": len(df),
            "items": _df_records(df),
        }

    @v1.get("/starvation", tags=["BOM Risk"])
    def get_starvation_risk(shortages_only: bool = False) -> Dict[str, Any]:
        marts = active_client().compute_analytical_marts()
        df = marts["bom_risk_mart"]
        if shortages_only:
            df = df[df["true_net_deficit_qty"] > 0]
        return {
            "count": len(df),
            "items": _df_records(df),
        }

    @v1.get("/ap-discrepancies", tags=["AP Reconciliation"])
    def get_ap_discrepancies(
        verdict: Optional[str] = Query(
            None,
            description="Filter by ap_verdict (DUPLICATE_INVOICE, RATE_ABOVE_PO, INVOICE_EXCEEDS_GRN, SHORT_DELIVERY_VARIANCE, UNMATCHED_PO, CLEAN_3WAY_MATCH)",
        ),
        flagged_only: bool = False,
        limit: int = Query(100, ge=1, le=5000),
    ) -> Dict[str, Any]:
        marts = active_client().compute_analytical_marts()
        df = marts.get("ap_reconciliation_mart")
        if df is not None and len(df) > 0:
            if flagged_only:
                df = df[df["ap_verdict"] != "CLEAN_3WAY_MATCH"]
            if verdict:
                df = df[df["ap_verdict"] == verdict]
            count = len(df)
            items = _df_records(df.head(limit))
        else:
            count = 0
            items = []
        return {
            "count": count,
            "summary": marts.get("ap_summary", {}),
            "items": items,
        }

    @v1.post("/simulate", tags=["Simulation"])
    def run_simulation(req: SimulationRequest) -> Dict[str, Any]:
        sim = active_client().compute_simulation_marts(
            transit_delay_days=req.transit_delay_days,
            quarantine_defect_pct=req.quarantine_defect_pct,
            demand_surge_multiplier=req.demand_surge_multiplier,
        )
        sim_bom = sim["simulated"].get("bom_risk_mart")
        if sim_bom is not None and len(sim_bom) > 0 and "hours_to_starvation_harmonized" in sim_bom.columns:
            min_hrs_vals = pd.to_numeric(sim_bom["hours_to_starvation_harmonized"], errors="coerce").dropna()
            min_hours_to_halt = float(min_hrs_vals.min()) if len(min_hrs_vals) > 0 else 48.0
        else:
            min_hours_to_halt = 48.0
        return {
            "simulation_parameters": sim["simulation_parameters"],
            "delta_net_exposure": sim["delta_net_exposure"],
            "delta_total_exposure": sim["delta_total_exposure"],
            "delta_min_hours_to_halt": sim["delta_min_hours_to_halt"],
            "min_hours_to_halt": min_hours_to_halt,
            "waterfall": sim["waterfall_data"],
            "exposure_summary": sim["simulated"]["financial_roi_mart"],
        }

    @v1.post("/overrides", tags=["Triage"])
    def approve_override(
        req: OverrideRequest,
        _: None = Depends(require_write_access),
    ) -> Dict[str, Any]:
        try:
            latency_ms = active_client().approve_harmonization_override(
                asn_line_id=req.asn_line_id,
                resolved_part_num=req.resolved_part_num,
                normalized_qty=req.normalized_qty,
                normalized_uom=req.normalized_uom,
                normalized_eta_date=req.normalized_eta_date,
                action=req.action,
                user=req.user,
            )
        except DatabaseWriteError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"status": "committed", "latency_ms": latency_ms, "asn_line_id": req.asn_line_id}

    @v1.delete("/overrides/{asn_line_id}", tags=["Triage"])
    def revert_override(
        asn_line_id: str,
        user: str = "api_operator",
        _: None = Depends(require_write_access),
    ) -> Dict[str, Any]:
        latency_ms = active_client().revert_planner_override(asn_line_id=asn_line_id, user=user)
        return {"status": "reverted", "latency_ms": latency_ms, "asn_line_id": asn_line_id}

    @v1.post("/overrides/reset", tags=["Triage"])
    def reset_overrides(_: None = Depends(require_write_access)) -> Dict[str, Any]:
        latency_ms = active_client().reset_planner_overrides()
        return {"status": "reset", "latency_ms": latency_ms}

    @v1.get("/audit", tags=["Audit"])
    def get_audit_ledger() -> Dict[str, Any]:
        df, chain_valid = active_client().get_verified_audit_ledger()
        return {
            "chain_valid": chain_valid,
            "count": len(df),
            "entries": _df_records(df),
        }

    @v1.post("/sql/query", tags=["Audit"])
    def execute_readonly_sql(req: SqlQueryRequest) -> Dict[str, Any]:
        if not _is_readonly_sql(req.query):
            raise HTTPException(
                status_code=400,
                detail="Only read-only SELECT, WITH, DESCRIBE, SHOW, or EXPLAIN queries are permitted.",
            )
        stripped = (req.query or "").strip().rstrip(";")
        c = active_client()
        try:
            df = c.execute_readonly_query(stripped)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Query failed: {exc}") from exc
        return {
            "count": len(df),
            "columns": [str(col) for col in df.columns],
            "rows": _df_records(df.head(req.limit)),
        }

    @v1.post("/harmonize/check", tags=["Harmonizer"])
    def check_harmonization(req: HarmonizeCheckRequest) -> Dict[str, Any]:
        part, method, conf = resolve_supplier_sku(
            req.raw_sku,
            req.po_part_num,
            catalog_map=active_client()._build_catalog_map(),
        )
        norm_qty = normalize_uom_quantity(
            req.raw_qty,
            req.raw_uom,
            req.target_uom,
            pack_size_ea=req.pack_size_ea,
            unit_weight_kg=req.unit_weight_kg,
        )
        parsed_dt = parse_asn_date(req.raw_eta_date, req.supplier_date_fmt) if req.raw_eta_date else None
        return {
            "resolved_part_num": part,
            "sku_match_method": method,
            "sku_confidence": conf,
            "normalized_qty": norm_qty,
            "target_uom": req.target_uom,
            "parsed_eta_date": str(parsed_dt) if parsed_dt else None,
        }

    @v1.post("/ingest/{table_name}/preview", tags=["Ingestion"])
    async def preview_ingest_file(
        table_name: str,
        file: UploadFile = File(...),
        explicit_mapping: Optional[str] = Form(None),
        stock_bucket_mode: Optional[str] = Form(None),
        date_format: Optional[str] = Form(None),
        sheet_name: Optional[str] = Form(None),
    ) -> Dict[str, Any]:
        table_key = table_name.upper()
        if table_key not in TABLE_SCHEMAS:
            raise HTTPException(status_code=400, detail=f"Unsupported target table '{table_name}'")

        parsed_mapping: Optional[Dict[str, str]] = None
        resolved_bucket_mode = "gross_physical"
        resolved_date_fmt = "DD/MM/YYYY"

        if explicit_mapping is not None and str(explicit_mapping).strip():
            try:
                profile = parse_mapping_profile(str(explicit_mapping), target_table=table_key)
            except (json.JSONDecodeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"Invalid explicit_mapping: {exc}") from exc
            parsed_mapping = profile["explicit_mapping"]
            resolved_bucket_mode = profile.get("stock_bucket_mode", resolved_bucket_mode)
            resolved_date_fmt = profile.get("date_format", resolved_date_fmt)

        if stock_bucket_mode is not None and str(stock_bucket_mode).strip():
            try:
                resolved_bucket_mode = normalize_stock_bucket_mode(stock_bucket_mode)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        if date_format is not None and str(date_format).strip():
            resolved_date_fmt = str(date_format).strip()

        content = await _read_bounded_upload(file, max_upload_bytes, resolved_upload_mb)
        try:
            sheets = list_excel_sheets(content, filename=file.filename)
            selected_sheet: str | int = (
                str(sheet_name).strip()
                if sheet_name and str(sheet_name).strip()
                else _pick_default_sheet(sheets, table_key)
            )
            raw_df = load_tabular_file(content, filename=file.filename, sheet_name=selected_sheet)
            suggested = suggest_column_mapping(raw_df, table_key, explicit_mapping=parsed_mapping)
            report = validate_and_prepare_table(
                raw_df,
                target_table=table_key,
                explicit_mapping=parsed_mapping,
                stock_bucket_mode=resolved_bucket_mode,
                date_format=resolved_date_fmt,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Failed parsing uploaded file: {exc}") from exc

        spec = TABLE_SCHEMAS[table_key]
        all_canon = get_all_canonical_columns(table_key)
        required_cols = list(spec["required"])
        optional_cols = [col for col in all_canon if col not in required_cols]

        return {
            "table_name": table_key,
            "filename": file.filename,
            "sheet_names": sheets,
            "selected_sheet": selected_sheet if isinstance(selected_sheet, str) else None,
            "row_count": len(raw_df),
            "raw_columns": [str(col) for col in raw_df.columns],
            "required_columns": required_cols,
            "optional_columns": optional_cols,
            "suggested_mapping": suggested,
            "sample_values": _extract_sample_values(raw_df),
            "sample_rows": _df_records(raw_df.head(5)),
            "is_valid": report.is_valid,
            "mapped_columns": report.mapped_columns,
            "missing_required": report.missing_required,
            "warnings": report.warnings,
            "stock_bucket_mode": resolved_bucket_mode,
            "date_format": resolved_date_fmt,
        }

    @v1.post("/ingest/{table_name}", tags=["Ingestion"])
    async def ingest_file(
        table_name: str,
        request: Request,
        file: UploadFile = File(...),
        explicit_mapping: Optional[str] = Form(
            None,
            description="Optional JSON object (or mapping profile) mapping source column headers to canonical columns.",
        ),
        stock_bucket_mode: Optional[str] = Form(
            None,
            description="Optional inventory bucket mode: 'gross_physical' (default) or 'unrestricted_only'.",
        ),
        date_format: Optional[str] = Form(
            None,
            description="Optional ambiguous date preference: 'DD/MM/YYYY' (default) or 'MM/DD/YYYY'.",
        ),
        sheet_name: Optional[str] = Form(
            None,
            description="Optional Excel worksheet name (defaults to first sheet).",
        ),
        _: None = Depends(require_write_access),
    ) -> Dict[str, Any]:
        raw_mapping = explicit_mapping if explicit_mapping is not None else request.query_params.get("explicit_mapping")
        raw_bucket_mode = (
            stock_bucket_mode if stock_bucket_mode is not None else request.query_params.get("stock_bucket_mode")
        )
        raw_date_fmt = date_format if date_format is not None else request.query_params.get("date_format")
        raw_sheet = sheet_name if sheet_name is not None else request.query_params.get("sheet_name")

        parsed_mapping: Optional[Dict[str, str]] = None
        resolved_bucket_mode = "gross_physical"
        resolved_date_fmt = "DD/MM/YYYY"

        table_key = table_name.upper()
        if table_key not in TABLE_SCHEMAS:
            raise HTTPException(status_code=400, detail=f"Unsupported target table '{table_name}'")

        if raw_mapping is not None and str(raw_mapping).strip():
            try:
                profile = parse_mapping_profile(str(raw_mapping), target_table=table_key)
            except (json.JSONDecodeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"Invalid explicit_mapping: {exc}") from exc
            parsed_mapping = profile["explicit_mapping"]
            resolved_bucket_mode = profile.get("stock_bucket_mode", resolved_bucket_mode)
            resolved_date_fmt = profile.get("date_format", resolved_date_fmt)

        if raw_bucket_mode is not None and str(raw_bucket_mode).strip():
            try:
                resolved_bucket_mode = normalize_stock_bucket_mode(raw_bucket_mode)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        if raw_date_fmt is not None and str(raw_date_fmt).strip():
            resolved_date_fmt = str(raw_date_fmt).strip()

        content = await _read_bounded_upload(file, max_upload_bytes, resolved_upload_mb)
        try:
            sheet_arg: str | int = str(raw_sheet).strip() if raw_sheet and str(raw_sheet).strip() else 0
            raw_df = load_tabular_file(content, filename=file.filename, sheet_name=sheet_arg)
            report = validate_and_prepare_table(
                raw_df,
                target_table=table_key,
                explicit_mapping=parsed_mapping,
                stock_bucket_mode=resolved_bucket_mode,
                date_format=resolved_date_fmt,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Failed parsing uploaded file: {exc}") from exc

        if not report.is_valid:
            msg = (
                report.warnings[0]
                if report.warnings and not report.missing_required
                else "Missing required columns for target table."
            )
            raise HTTPException(
                status_code=422,
                detail={
                    "message": msg,
                    "missing_required": report.missing_required,
                    "mapped_columns": report.mapped_columns,
                },
            )

        c = active_client()
        rows = c.ingest_table(report.table_name, report.dataframe)
        return {
            "status": "ingested",
            "table_name": report.table_name,
            "rows_loaded": rows,
            "mapped_columns": report.mapped_columns,
            "stock_bucket_mode": resolved_bucket_mode,
            "warnings": report.warnings,
            "state_version": c.state_version,
        }

    @v1.get("/templates", tags=["Ingestion"])
    def download_all_templates(include_examples: bool = False) -> Response:
        content = export_all_templates_xlsx(include_example_rows=include_examples)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="tonoplast_starter_templates.xlsx"'},
        )

    @v1.get("/templates/{table_name}", tags=["Ingestion"])
    def download_table_template(
        table_name: str,
        format: str = Query("csv", description="Template format: 'csv' or 'xlsx'"),
        include_example: bool = False,
    ) -> Response:
        try:
            content, filename, media_type = export_table_template(
                table_name,
                fmt=format,
                include_example_row=include_example,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @v1.post("/workspace/load-demo", tags=["System"])
    def load_demo_workspace(
        extra_asns: int = Query(480, ge=0, le=10000),
        _: None = Depends(require_write_access),
    ) -> Dict[str, Any]:
        c = active_client()
        mode, elapsed_ms = c.load_demo_dataset(extra_asns=extra_asns)
        return {
            "status": "demo_loaded",
            "engine_mode": mode,
            "latency_ms": elapsed_ms,
            "state_version": c.state_version,
        }

    @v1.post("/workspace/clear", tags=["System"])
    def clear_workspace_endpoint(
        delete_csvs: bool = True,
        _: None = Depends(require_write_access),
    ) -> Dict[str, Any]:
        c = active_client()
        mode, elapsed_ms = c.clear_workspace(delete_csvs=delete_csvs)
        return {
            "status": "cleared",
            "engine_mode": mode,
            "latency_ms": elapsed_ms,
            "state_version": c.state_version,
        }

    @v1.get("/export/reconciliation", tags=["Export"])
    def export_reconciliation_pack() -> Response:
        content = active_client().export_reconciliation_workbook()
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="tonoplast_reconciliation_pack.xlsx"'},
        )

    api.include_router(v1)

    web_dist = resolve_web_dist_dir()
    if web_dist is not None:
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            api.mount("/assets", StaticFiles(directory=str(assets_dir)), name="spa-assets")
        images_dir = web_dist / "images"
        if images_dir.is_dir():
            api.mount("/images", StaticFiles(directory=str(images_dir)), name="spa-images")

        @api.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> Response:
            if full_path.startswith("api/") or full_path in {"health", "docs", "redoc", "openapi.json"}:
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (web_dist / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(web_dist.resolve()):
                return FileResponse(candidate)
            return FileResponse(web_dist / "index.html")

    return api


app = create_app()
