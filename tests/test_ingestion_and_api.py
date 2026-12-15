"""Tests for CSV/Excel Ingestion Pipeline, Reconciliation Truthfulness, and FastAPI REST API."""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from fastapi.testclient import TestClient
import pandas as pd

from tonoplast.api.server import create_app
from tonoplast.app.tabs.tab_data_and_sql import UNMAPPED_COLUMN_LABEL, build_interactive_explicit_mapping
from tonoplast.engine import TonoplastClient, reset_shared_clients
from tonoplast.ingestion import (
    build_mapping_profile,
    load_tabular_file,
    parse_mapping_profile,
    validate_and_prepare_table,
)


def test_csv_and_excel_ingestion_auto_mapping(tmp_path) -> None:
    # 1. Messy CSV supplier dispatch headers
    csv_bytes = (
        "Dispatch No,PO No,Vendor SKU,Shipped Qty,Unit,ETA\n"
        "ASN-CSV-1,PO-2026-8801,6204ZZ,10,BOX_100,2026-10-12\n"
    ).encode("utf-8")
    raw_csv = load_tabular_file(csv_bytes, filename="supplier_asn.csv")
    rep_csv = validate_and_prepare_table(raw_csv, "ASN_LINES_RAW")
    assert rep_csv.is_valid is True
    assert rep_csv.rows_loaded == 1
    assert rep_csv.dataframe.iloc[0]["po_number_ref"] == "PO-2026-8801"
    assert rep_csv.dataframe.iloc[0]["raw_shipped_uom"] == "BOX_100"
    assert rep_csv.dataframe.iloc[0]["legacy_etl_status"] == "PENDING_RECON"

    # 2. Excel (.xlsx) upload via openpyxl
    xlsx_path = tmp_path / "inventory.xlsx"
    pd.DataFrame(
        [
            {"SKU": "ENG-BRG-6204-01", "Physical Qty": 500, "Hold Qty": 25},
        ]
    ).to_excel(xlsx_path, index=False, engine="openpyxl")
    raw_xlsx = load_tabular_file(xlsx_path)
    rep_xlsx = validate_and_prepare_table(raw_xlsx, "WAREHOUSE_INVENTORY_LEDGER")
    assert rep_xlsx.is_valid is True
    assert rep_xlsx.dataframe.iloc[0]["wms_physical_counted_qty"] == 500.0
    assert rep_xlsx.dataframe.iloc[0]["quality_hold_qty"] == 25.0

    # 3. Missing required column fails cleanly
    bad_df = pd.DataFrame([{"foo": 1}])
    bad_rep = validate_and_prepare_table(bad_df, "ASN_LINES_RAW")
    assert bad_rep.is_valid is False
    assert "po_number_ref" in bad_rep.missing_required


def test_ingestion_missing_fields_honest_defaults_and_warnings() -> None:
    """Missing financial or ETA columns must default honestly (0.0 / blank) with explicit warnings."""
    po_df = pd.DataFrame([{"po_number": "PO-101", "internal_part_num": "PART-A", "ordered_qty": 100}])
    po_rep = validate_and_prepare_table(po_df, "PURCHASE_ORDER_LINES")
    assert po_rep.is_valid is True
    assert float(po_rep.dataframe.iloc[0]["unit_price"]) == 0.0
    assert pd.isna(po_rep.dataframe.iloc[0]["promised_delivery_date"])
    assert any("unit_price" in w for w in po_rep.warnings)

    item_df = pd.DataFrame([{"internal_part_num": "PART-A", "part_description": "Bearing", "base_uom": "EA"}])
    item_rep = validate_and_prepare_table(item_df, "ITEM_MASTER")
    assert float(item_rep.dataframe.iloc[0]["standard_cost"]) == 0.0
    assert any("standard_cost" in w for w in item_rep.warnings)

    asn_df = pd.DataFrame(
        [{"po_number_ref": "PO-101", "raw_supplier_sku": "PART-A", "raw_shipped_qty": 50, "raw_shipped_uom": "EA"}]
    )
    asn_rep = validate_and_prepare_table(asn_df, "ASN_LINES_RAW")
    assert asn_rep.dataframe.iloc[0]["supplier_id"] == "UNSPECIFIED"
    assert asn_rep.dataframe.iloc[0]["raw_eta_date"] == ""
    assert asn_rep.dataframe.iloc[0]["legacy_etl_status"] == "PENDING_RECON"
    assert any("raw_eta_date" in w for w in asn_rep.warnings)

    # Legacy *_inr header uploads still auto-map seamlessly
    legacy_po = pd.DataFrame(
        [{"po_number": "PO-102", "internal_part_num": "PART-A", "ordered_qty": 50, "unit_price_inr": 42.5}]
    )
    legacy_rep = validate_and_prepare_table(legacy_po, "PURCHASE_ORDER_LINES")
    assert float(legacy_rep.dataframe.iloc[0]["unit_price"]) == 42.5


def test_unmatched_po_and_short_against_po_surface_in_queue(tmp_path) -> None:
    """ASNs with unknown PO numbers or short PO quantities must appear in triage_queue without BOM data."""
    api = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(api) as client:
        po_csv = (
            "po_number,internal_part_num,ordered_qty,ordered_uom\n"
            "PO-REAL-1,PART-100,200,EA\n"
        ).encode("utf-8")
        assert (
            client.post("/api/v1/ingest/PURCHASE_ORDER_LINES", files={"file": ("po.csv", po_csv, "text/csv")}).status_code
            == 200
        )

        asn_csv = (
            "asn_line_id,po_number_ref,raw_supplier_sku,raw_shipped_qty,raw_shipped_uom,raw_eta_date\n"
            "ASN-MATCH-SHORT,PO-REAL-1,PART-100,120,EA,2026-10-15\n"
            "ASN-ORPHAN-PO,PO-TYPO-999,PART-100,100,EA,2026-10-15\n"
            "ASN-NO-ETA,PO-REAL-1,PART-100,200,EA,\n"
        ).encode("utf-8")
        r_up = client.post("/api/v1/ingest/ASN_LINES_RAW", files={"file": ("asn.csv", asn_csv, "text/csv")})
        assert r_up.status_code == 200

        triage = client.get("/api/v1/triage").json()
        by_id = {row["asn_line_id"]: row for row in triage["items"]}
        assert by_id["ASN-ORPHAN-PO"]["operational_verdict"] == "UNMATCHED_PO"
        assert by_id["ASN-MATCH-SHORT"]["operational_verdict"] == "SHORT_AGAINST_PO"
        assert by_id["ASN-NO-ETA"]["operational_verdict"] == "INVALID_OR_MISSING_ETA"


def test_rest_api_endpoints_and_multipart_upload(tmp_path) -> None:
    api = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=True)
    with TestClient(api) as client:
        r_health = client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["engine_mode"] == "DUCKDB_EMBEDDED"

        r_sum = client.get("/api/v1/summary")
        assert r_sum.status_code == 200
        assert r_sum.json()["exposure_summary"]["net_exposure"] == 52905000.0

        r_tri = client.get("/api/v1/triage")
        assert r_tri.status_code == 200
        assert r_tri.json()["count"] == 13

        r_sim = client.post(
            "/api/v1/simulate",
            json={"transit_delay_days": 3, "quarantine_defect_pct": 0.2, "demand_surge_multiplier": 1.25},
        )
        assert r_sim.status_code == 200
        assert r_sim.json()["delta_net_exposure"] > 0
        assert len(r_sim.json()["waterfall"]) == 5

        r_harm = client.post(
            "/api/v1/harmonize/check",
            json={
                "raw_sku": "6204ZZ",
                "po_part_num": "ENG-BRG-6204-01",
                "raw_qty": 22,
                "raw_uom": "BOX_100",
                "target_uom": "EA",
                "raw_eta_date": "12/10/2026",
                "supplier_date_fmt": "DD/MM/YYYY",
            },
        )
        assert r_harm.status_code == 200
        body = r_harm.json()
        assert body["resolved_part_num"] == "ENG-BRG-6204-01"
        assert body["normalized_qty"] == 2200.0
        assert body["parsed_eta_date"] == "2026-10-12"

        # Upload XLSX catalog via API
        buf = BytesIO()
        pd.DataFrame(
            [{"Vendor ID": "SUP-T2-206", "Vendor SKU": "API-INJ-99", "SKU": "ENG-INJ-PZO-22"}]
        ).to_excel(buf, index=False, engine="openpyxl")
        buf.seek(0)
        r_up = client.post(
            "/api/v1/ingest/SUPPLIER_CATALOG_CROSS_REF",
            files={"file": ("catalog.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r_up.status_code == 200
        assert r_up.json()["rows_loaded"] == 1

        # Override commit & audit check
        r_ov = client.post(
            "/api/v1/overrides",
            json={
                "asn_line_id": "ASN-L-9011",
                "resolved_part_num": "AXL-HUB-DUC-14",
                "normalized_qty": 600.0,
                "normalized_uom": "EA",
                "normalized_eta_date": "2026-10-12",
            },
        )
        assert r_ov.status_code == 200
        r_aud = client.get("/api/v1/audit")
        assert r_aud.status_code == 200
        assert r_aud.json()["chain_valid"] is True


def test_empty_workspace_templates_and_shared_api_ui_sync(tmp_path) -> None:
    """Verifies empty mode, template round-trip, finite simulation, and API/UI state sharing."""
    import math
    from openpyxl import load_workbook
    from tonoplast.engine import TonoplastClient, get_shared_client, reset_shared_clients

    reset_shared_clients()
    db_file = str(tmp_path / "tonoplast_db.duckdb")
    api = create_app(data_dir=str(tmp_path), db_path=db_file, demo_mode=False, shared=True)
    shared_ui_client = get_shared_client(data_dir=str(tmp_path), db_path=db_file, demo_mode=False)

    try:
        assert api.state.client is shared_ui_client

        with TestClient(api) as client:
            r_health = client.get("/health")
            assert r_health.status_code == 200
            assert r_health.json()["demo_mode"] is False

            # Empty simulation must return finite floats (no NaN)
            r_sim = client.post(
                "/api/v1/simulate",
                json={"transit_delay_days": 2, "quarantine_defect_pct": 0.1, "demand_surge_multiplier": 1.2},
            )
            assert r_sim.status_code == 200
            assert math.isfinite(r_sim.json()["delta_min_hours_to_halt"])
            assert r_sim.json()["exposure_summary"]["estimated_expedite_cost"] == 0.0

            # No synthetic demo CSVs written into empty data_dir
            assert not (tmp_path / "asn_lines_raw.csv").exists()

            # Starter workbook contains guide + 9 currency-neutral template sheets
            r_all_tpl = client.get("/api/v1/templates")
            assert r_all_tpl.status_code == 200
            wb = load_workbook(BytesIO(r_all_tpl.content))
            assert "00_UPLOAD_GUIDE" in wb.sheetnames
            assert "ASN_LINES_RAW" in wb.sheetnames
            assert "SUPPLIER_INVOICES" in wb.sheetnames
            assert len(wb.sheetnames) == 10
            item_headers = [c.value for c in wb["ITEM_MASTER"][1]]
            assert "standard_cost" in item_headers
            assert "standard_cost_inr" not in item_headers

            # Single-table example CSV can be parsed, validated, and uploaded directly
            r_csv_tpl = client.get("/api/v1/templates/ASN_LINES_RAW?format=csv&include_example=true")
            assert r_csv_tpl.status_code == 200
            parsed = load_tabular_file(r_csv_tpl.content, filename="asn_lines_raw_template.csv")
            prep = validate_and_prepare_table(parsed, "ASN_LINES_RAW")
            assert prep.is_valid is True
            assert prep.rows_loaded == 1

            # Header-only blank CSV cleanly returns 422
            r_blank_tpl = client.get("/api/v1/templates/ASN_LINES_RAW?format=csv&include_example=false")
            r_blank_up = client.post(
                "/api/v1/ingest/ASN_LINES_RAW",
                files={"file": ("empty.csv", r_blank_tpl.content, "text/csv")},
            )
            assert r_blank_up.status_code == 422

            # Upload via REST API immediately updates shared UI client RAM + DuckDB state
            r_up = client.post(
                "/api/v1/ingest/ASN_LINES_RAW",
                files={"file": ("asn_example.csv", r_csv_tpl.content, "text/csv")},
            )
            assert r_up.status_code == 200
            assert r_up.json()["rows_loaded"] == 1
            assert len(shared_ui_client.tables["ASN_LINES_RAW"]) == 1

            # Partial user file on disk with demo_mode=True does NOT overwrite user CSVs
            isolated = TonoplastClient(data_dir=str(tmp_path), db_path=":memory:", demo_mode=True)
            tables = isolated.ensure_data_loaded()
            assert len(tables["ASN_LINES_RAW"]) == 1
            assert len(tables["ITEM_MASTER"]) == 0
            isolated.close()

            # Load demo & clear via API
            r_demo = client.post("/api/v1/workspace/load-demo?extra_asns=10")
            assert r_demo.status_code == 200
            assert len(shared_ui_client.tables["ASN_LINES_RAW"]) > 10

            r_clr = client.post("/api/v1/workspace/clear")
            assert r_clr.status_code == 200
            assert len(shared_ui_client.tables["ASN_LINES_RAW"]) == 0
    finally:
        reset_shared_clients()


def test_reconciliation_workbook_export_and_endpoint(tmp_path) -> None:
    """Verifies multi-sheet Reconciliation .xlsx export on populated and empty workspaces."""
    from openpyxl import load_workbook

    # 1. Populated workspace with an approved override so audit trail has entries
    api_pop = create_app(data_dir=str(tmp_path / "pop"), db_path=":memory:", demo_mode=True, shared=False)
    with TestClient(api_pop) as client:
        r_ov = client.post(
            "/api/v1/overrides",
            json={
                "asn_line_id": "ASN-L-9011",
                "resolved_part_num": "AXL-HUB-DUC-14",
                "normalized_qty": 600.0,
                "normalized_uom": "EA",
                "normalized_eta_date": "2026-10-12",
            },
        )
        assert r_ov.status_code == 200

        r_exp = client.get("/api/v1/export/reconciliation")
        assert r_exp.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in r_exp.headers["content-type"]

        wb = load_workbook(BytesIO(r_exp.content))
        assert wb.sheetnames == [
            "Executive_Summary",
            "ASN_Reconciliation",
            "True_ATP_&_Phantom_Stock",
            "BOM_Starvation_Risks",
            "AP_3Way_Reconciliation",
            "SHA256_Audit_Ledger",
        ]
        summary_vals = {
            ws_row[0]: ws_row[1]
            for ws_row in wb["Executive_Summary"].iter_rows(min_row=2, values_only=True)
        }
        assert summary_vals["Local Integrity Hash Chain"] == "VERIFIED"
        assert summary_vals["Exceptions Queued"] == 13
        assert summary_vals["Total ASNs Evaluated"] >= 13
        # Resolving ASN-L-9011 to 600 EA clears INV-L-9007's 2,604,000 GRN excess (9,790,500 -> 7,186,500)
        assert summary_vals["Blocked AP Cash Leak"] == 7186500.0

        asn_headers = [c.value for c in wb["ASN_Reconciliation"][1]]
        assert "qty_variance" in asn_headers
        assert wb["ASN_Reconciliation"].max_row == 14
        assert wb["AP_3Way_Reconciliation"].max_row == 12
        assert wb["SHA256_Audit_Ledger"].max_row >= 2

    # 2. Empty workspace produces valid 6-sheet workbook with 0 data rows cleanly
    api_empty = create_app(data_dir=str(tmp_path / "empty"), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(api_empty) as client:
        r_empty_exp = client.get("/api/v1/export/reconciliation")
        assert r_empty_exp.status_code == 200
        wb_empty = load_workbook(BytesIO(r_empty_exp.content))
        assert len(wb_empty.sheetnames) == 6
        assert wb_empty["ASN_Reconciliation"].max_row == 1
        assert wb_empty["BOM_Starvation_Risks"].max_row == 1
        assert wb_empty["AP_3Way_Reconciliation"].max_row == 1
        assert wb_empty["SHA256_Audit_Ledger"].max_row == 1


def test_api_security_upload_cap_and_plugin_discovery(tmp_path, monkeypatch) -> None:
    """Verifies API key enforcement, upload size caps, RBAC plugin checks, and entry-point discovery."""
    import importlib.metadata
    from tonoplast.engine import TonoplastClient
    from tonoplast.engine.plugins import TenantContext

    # 1. Auto-discovery of external entry-point plugins on TonoplastClient init
    class MockConnector:
        name = "mock_erp"

        def fetch_table(self, table_name: str, tenant: TenantContext) -> pd.DataFrame:
            return pd.DataFrame()

    class MockEntryPoint:
        name = "mock_erp"

        def load(self):
            def init_plugin(reg) -> None:
                reg.register_connector(MockConnector())

            return init_plugin

    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda group=None: [MockEntryPoint()] if group == "tonoplast.plugins" else [],
    )

    client_with_plugin = TonoplastClient(data_dir=str(tmp_path / "plg"), db_path=":memory:", demo_mode=False)
    assert client_with_plugin.plugins.discovered_plugins == ["mock_erp"]
    assert "mock_erp" in client_with_plugin.plugins.connectors
    marts_plg = client_with_plugin.compute_analytical_marts()
    assert marts_plg["telemetry"]["plugins"]["discovered"] == ["mock_erp"]
    assert marts_plg["telemetry"]["plugins"]["connectors"] == ["mock_erp"]
    client_with_plugin.close()

    # 2. API key auth, bounded upload size cap, and plugin AuthProvider write guards
    api = create_app(
        data_dir=str(tmp_path / "sec"),
        db_path=":memory:",
        demo_mode=False,
        shared=False,
        api_key="top-secret-token",
        max_upload_mb=0.001,
    )
    with TestClient(api) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/summary").status_code == 401
        assert client.get("/api/v1/summary", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/api/v1/summary", headers={"Authorization": "Bearer top-secret-token"}).status_code == 200

        headers = {"X-API-Key": "top-secret-token"}
        oversized_csv = ("po_number_ref,raw_supplier_sku,raw_shipped_qty,raw_shipped_uom\n" + ("PO-1,SKU-1,10,EA\n" * 150)).encode("utf-8")
        r_big = client.post(
            "/api/v1/ingest/ASN_LINES_RAW",
            headers=headers,
            files={"file": ("big.csv", oversized_csv, "text/csv")},
        )
        assert r_big.status_code == 413

        small_csv = b"po_number_ref,raw_supplier_sku,raw_shipped_qty,raw_shipped_uom\nPO-1,SKU-1,10,EA\n"
        r_ok = client.post(
            "/api/v1/ingest/ASN_LINES_RAW",
            headers=headers,
            files={"file": ("small.csv", small_csv, "text/csv")},
        )
        assert r_ok.status_code == 200

        class ReadOnlyAuth:
            def current_tenant(self) -> TenantContext:
                return TenantContext(user_id="viewer_1", roles=("viewer",))

            def can_approve_override(self, tenant: TenantContext) -> bool:
                return False

        api.state.client.plugins.set_auth_provider(ReadOnlyAuth())
        assert client.get("/api/v1/triage", headers=headers).status_code == 200
        assert (
            client.post(
                "/api/v1/overrides",
                headers=headers,
                json={
                    "asn_line_id": "ASN-1",
                    "resolved_part_num": "SKU-1",
                    "normalized_qty": 10.0,
                    "normalized_uom": "EA",
                    "normalized_eta_date": "2026-10-12",
                },
            ).status_code
            == 403
        )
        assert client.post("/api/v1/workspace/clear", headers=headers).status_code == 403


def test_sap_mb52_and_me2n_round_trip(tmp_path) -> None:
    """Verifies anonymized SAP MB52 and ME2N exports ingest and round-trip through loader, API, and DuckDB."""
    mb52_csv = (
        b"Material,Plant,Storage Location,Unrestricted,In Quality Insp.\n"
        b'MAT-SAP-1001,PLT-01,SLOC-A1,"1,250",40\n'
        b"MAT-SAP-1002,PLT-02,SLOC-B2,300,0\n"
    )

    raw_mb52 = load_tabular_file(mb52_csv, filename="sap_mb52.csv")
    rep_mb52 = validate_and_prepare_table(raw_mb52, "WAREHOUSE_INVENTORY_LEDGER")
    assert rep_mb52.is_valid is True
    assert rep_mb52.rows_loaded == 2
    assert rep_mb52.mapped_columns == {
        "Material": "internal_part_num",
        "Plant": "facility_code",
        "Storage Location": "storage_bin_id",
        "Unrestricted": "wms_physical_counted_qty",
        "In Quality Insp.": "quality_hold_qty",
    }
    assert rep_mb52.dataframe.iloc[0]["internal_part_num"] == "MAT-SAP-1001"
    assert rep_mb52.dataframe.iloc[0]["facility_code"] == "PLT-01"
    assert rep_mb52.dataframe.iloc[0]["storage_bin_id"] == "SLOC-A1"
    assert float(rep_mb52.dataframe.iloc[0]["wms_physical_counted_qty"]) == 1250.0
    assert float(rep_mb52.dataframe.iloc[0]["quality_hold_qty"]) == 40.0
    assert float(rep_mb52.dataframe.iloc[0]["erp_system_on_hand_qty"]) == 1250.0

    me2n_buf = BytesIO()
    pd.DataFrame(
        [
            {
                "Material": "MAT-SAP-1001",
                "Plant": "PLT-01",
                "Storage Location": "SLOC-A1",
                "Purchasing Document": "4500000101",
                "Open Quantity": 500,
                "Order Unit": "EA",
                "Delivery Date": "2026-11-15",
            },
            {
                "Material": "MAT-SAP-1002",
                "Plant": "PLT-02",
                "Storage Location": "SLOC-B2",
                "Purchasing Document": "4500000102",
                "Open Quantity": 250,
                "Order Unit": "KG",
                "Delivery Date": "2026-11-20",
            },
        ]
    ).to_excel(me2n_buf, index=False, engine="openpyxl")
    me2n_bytes = me2n_buf.getvalue()

    raw_me2n = load_tabular_file(me2n_bytes, filename="sap_me2n.xlsx")
    rep_me2n = validate_and_prepare_table(raw_me2n, "PURCHASE_ORDER_LINES")
    assert rep_me2n.is_valid is True
    assert rep_me2n.rows_loaded == 2
    assert rep_me2n.mapped_columns == {
        "Material": "internal_part_num",
        "Purchasing Document": "po_number",
        "Open Quantity": "ordered_qty",
        "Order Unit": "ordered_uom",
        "Delivery Date": "promised_delivery_date",
    }
    assert str(rep_me2n.dataframe.iloc[0]["po_number"]) == "4500000101"
    assert rep_me2n.dataframe.iloc[0]["internal_part_num"] == "MAT-SAP-1001"
    assert float(rep_me2n.dataframe.iloc[0]["ordered_qty"]) == 500.0
    assert rep_me2n.dataframe.iloc[0]["ordered_uom"] == "EA"
    assert rep_me2n.dataframe.iloc[0]["promised_delivery_date"] == "2026-11-15"

    api = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(api) as client:
        r_mb52 = client.post(
            "/api/v1/ingest/WAREHOUSE_INVENTORY_LEDGER",
            files={"file": ("sap_mb52.csv", mb52_csv, "text/csv")},
        )
        assert r_mb52.status_code == 200
        assert r_mb52.json()["rows_loaded"] == 2

        r_me2n = client.post(
            "/api/v1/ingest/PURCHASE_ORDER_LINES",
            files={
                "file": (
                    "sap_me2n.xlsx",
                    me2n_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert r_me2n.status_code == 200
        assert r_me2n.json()["rows_loaded"] == 2

        assert len(api.state.client.tables["WAREHOUSE_INVENTORY_LEDGER"]) == 2
        assert len(api.state.client.tables["PURCHASE_ORDER_LINES"]) == 2
        assert client.get("/api/v1/summary").status_code == 200

        inv_rows = api.state.client.conn.execute(
            "SELECT internal_part_num, facility_code, storage_bin_id, wms_physical_counted_qty, quality_hold_qty "
            "FROM tonoplast.WAREHOUSE_INVENTORY_LEDGER ORDER BY internal_part_num"
        ).fetchall()
        assert inv_rows == [
            ("MAT-SAP-1001", "PLT-01", "SLOC-A1", 1250.0, 40.0),
            ("MAT-SAP-1002", "PLT-02", "SLOC-B2", 300.0, 0.0),
        ]

        po_rows = api.state.client.conn.execute(
            "SELECT po_number, internal_part_num, ordered_qty, ordered_uom, CAST(promised_delivery_date AS VARCHAR) "
            "FROM tonoplast.PURCHASE_ORDER_LINES ORDER BY po_number"
        ).fetchall()
        assert po_rows == [
            ("4500000101", "MAT-SAP-1001", 500.0, "EA", "2026-11-15"),
            ("4500000102", "MAT-SAP-1002", 250.0, "KG", "2026-11-20"),
        ]


def test_issue7_regional_dates_string_ids_and_duplicate_aliases(tmp_path) -> None:
    """Covers #7: regional DATE normalization, leading-zero / .0 ID preservation, and duplicate alias safety."""
    # 1. Regional dates (DD.MM.YYYY, DD/MM/YYYY, and invalid date fallback) insert cleanly into DuckDB DATE columns
    po_df = pd.DataFrame(
        [
            {
                "Purchasing Document": 4500000101.0,
                "Material": "000010004521",
                "Open Quantity": 500,
                "Order Date": "01/11/2026",
                "Delivery Date": "15.11.2026",
            },
            {
                "Purchasing Document": None,
                "Material": "0001",
                "Open Quantity": 100,
                "Order Date": "2026-11-02",
                "Delivery Date": "TBD",
            },
        ]
    )
    rep_po = validate_and_prepare_table(po_df, "PURCHASE_ORDER_LINES")
    assert rep_po.is_valid is True
    assert rep_po.dataframe.iloc[0]["po_number"] == "4500000101"
    assert rep_po.dataframe.iloc[0]["internal_part_num"] == "000010004521"
    assert rep_po.dataframe.iloc[1]["po_number"] == ""
    assert rep_po.dataframe.iloc[1]["internal_part_num"] == "0001"
    assert rep_po.dataframe.iloc[0]["order_date"] == "2026-11-01"
    assert rep_po.dataframe.iloc[0]["promised_delivery_date"] == "2026-11-15"
    assert rep_po.dataframe.iloc[1]["order_date"] == "2026-11-02"
    assert pd.isna(rep_po.dataframe.iloc[1]["promised_delivery_date"])
    assert any("promised_delivery_date" in w and "unparseable" in w for w in rep_po.warnings)

    client = TonoplastClient(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False)
    try:
        client.bootstrap_schema_and_data()
        assert client.ingest_table("PURCHASE_ORDER_LINES", rep_po.dataframe) == 2
        db_po = client.conn.execute(
            "SELECT po_number, internal_part_num, CAST(order_date AS VARCHAR), CAST(promised_delivery_date AS VARCHAR) "
            "FROM tonoplast.PURCHASE_ORDER_LINES ORDER BY internal_part_num"
        ).fetchall()
        assert db_po == [
            ("4500000101", "000010004521", "2026-11-01", "2026-11-15"),
            ("", "0001", "2026-11-02", None),
        ]

        # 2. Leading zeros preserved when loaded via CSV (BOM + semicolon) and Excel
        bom_semi_csv = (
            "\ufeffpo_number;internal_part_num;ordered_qty;promised_delivery_date\n"
            "0004500009;000010004521;75;22.11.2026\n"
        ).encode("utf-8")
        raw_semi = load_tabular_file(bom_semi_csv, filename="eu_po.csv")
        rep_semi = validate_and_prepare_table(raw_semi, "PURCHASE_ORDER_LINES")
        assert rep_semi.is_valid is True
        assert rep_semi.dataframe.iloc[0]["po_number"] == "0004500009"
        assert rep_semi.dataframe.iloc[0]["internal_part_num"] == "000010004521"
        assert rep_semi.dataframe.iloc[0]["promised_delivery_date"] == "2026-11-22"

        # 3. SUPPLIER_CATALOG_CROSS_REF regional effective_date and string boolean coercion
        xref_csv = (
            b"supplier_id,supplier_part_num,internal_part_num,is_active,effective_date\n"
            b"0012,V-001,000010004521,false,15.11.2026\n"
        )
        rep_xref = validate_and_prepare_table(load_tabular_file(xref_csv, filename="xref.csv"), "SUPPLIER_CATALOG_CROSS_REF")
        assert rep_xref.is_valid is True
        assert rep_xref.dataframe.iloc[0]["supplier_id"] == "0012"
        assert bool(rep_xref.dataframe.iloc[0]["is_active"]) is False
        assert rep_xref.dataframe.iloc[0]["effective_date"] == "2026-11-15"
        assert client.ingest_table("SUPPLIER_CATALOG_CROSS_REF", rep_xref.dataframe) == 1
    finally:
        client.close()

    # 4. Duplicate mapped aliases never produce duplicate columns or crash validation
    dup_df = pd.DataFrame(
        [{"Material": "0001", "Storage Location": "SL1", "Location": "LOC1", "Unrestricted": 10}]
    )
    rep_dup = validate_and_prepare_table(dup_df, "WAREHOUSE_INVENTORY_LEDGER")
    assert rep_dup.is_valid is True
    assert rep_dup.dataframe.columns.is_unique
    assert rep_dup.dataframe.iloc[0]["storage_bin_id"] == "SL1"
    assert any("Location" in w and "storage_bin_id" in w for w in rep_dup.warnings)

    # Exact canonical column wins over alias regardless of column order
    dup_exact = pd.DataFrame(
        [{"Material": "0001", "Location": "LOC1", "storage_bin_id": "BIN-EXACT", "Unrestricted": 10}]
    )
    rep_exact = validate_and_prepare_table(dup_exact, "WAREHOUSE_INVENTORY_LEDGER")
    assert rep_exact.is_valid is True
    assert rep_exact.dataframe.columns.is_unique
    assert rep_exact.dataframe.iloc[0]["storage_bin_id"] == "BIN-EXACT"


def test_issue8_api_explicit_mapping_and_stock_bucket_mode(tmp_path) -> None:
    """Covers #8: POST /api/v1/ingest explicit_mapping overrides, validation errors, and unrestricted stock mode."""
    api = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    custom_po_csv = (
        b"Vendor Order Ref,Material Num,Order Qty,Expected Date\n"
        b"000450000101,000010004521,250,15.11.2026\n"
    )
    with TestClient(api) as client:
        # Without explicit_mapping, unknown headers fail cleanly with 422
        r_fail = client.post(
            "/api/v1/ingest/PURCHASE_ORDER_LINES",
            files={"file": ("custom_po.csv", custom_po_csv, "text/csv")},
        )
        assert r_fail.status_code == 422

        # Invalid explicit_mapping returns 400
        r_bad_json = client.post(
            "/api/v1/ingest/PURCHASE_ORDER_LINES",
            files={"file": ("custom_po.csv", custom_po_csv, "text/csv")},
            data={"explicit_mapping": "{bad-json"},
        )
        assert r_bad_json.status_code == 400

        r_bad_col = client.post(
            "/api/v1/ingest/PURCHASE_ORDER_LINES",
            files={"file": ("custom_po.csv", custom_po_csv, "text/csv")},
            data={"explicit_mapping": json.dumps({"Vendor Order Ref": "nonexistent_column"})},
        )
        assert r_bad_col.status_code == 400

        # Valid explicit_mapping succeeds without modifying loader.py aliases
        mapping = {
            "Vendor Order Ref": "po_number",
            "Material Num": "internal_part_num",
            "Order Qty": "ordered_qty",
            "Expected Date": "promised_delivery_date",
        }
        r_ok = client.post(
            "/api/v1/ingest/PURCHASE_ORDER_LINES",
            files={"file": ("custom_po.csv", custom_po_csv, "text/csv")},
            data={"explicit_mapping": json.dumps(mapping)},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["rows_loaded"] == 1
        assert client.get("/api/v1/summary").status_code == 200

        po_rows = api.state.client.conn.execute(
            "SELECT po_number, internal_part_num, ordered_qty, CAST(promised_delivery_date AS VARCHAR) "
            "FROM tonoplast.PURCHASE_ORDER_LINES"
        ).fetchall()
        assert po_rows == [("000450000101", "000010004521", 250.0, "2026-11-15")]

        # Stock-bucket mode: unrestricted_only avoids double-subtracting disjoint QA holds
        item_csv = b"internal_part_num,part_description,base_uom\nMAT-SAP-1001,Bearing,EA\n"
        assert (
            client.post("/api/v1/ingest/ITEM_MASTER", files={"file": ("items.csv", item_csv, "text/csv")}).status_code
            == 200
        )

        mb52_csv = (
            b"Material,Plant,Storage Location,Unrestricted,In Quality Insp.\n"
            b"MAT-SAP-1001,PLT-01,SLOC-A1,1250,40\n"
        )
        r_bad_mode = client.post(
            "/api/v1/ingest/WAREHOUSE_INVENTORY_LEDGER",
            files={"file": ("mb52.csv", mb52_csv, "text/csv")},
            data={"stock_bucket_mode": "invalid_mode"},
        )
        assert r_bad_mode.status_code == 400

        r_inv = client.post(
            "/api/v1/ingest/WAREHOUSE_INVENTORY_LEDGER",
            files={"file": ("mb52.csv", mb52_csv, "text/csv")},
            data={"stock_bucket_mode": "unrestricted_only"},
        )
        assert r_inv.status_code == 200
        assert r_inv.json()["stock_bucket_mode"] == "unrestricted_only"

        inv_items = client.get("/api/v1/inventory").json()["items"]
        assert len(inv_items) == 1
        assert inv_items[0]["wms_physical_counted_qty"] == 1290.0
        assert inv_items[0]["quality_hold_qty"] == 40.0
        assert inv_items[0]["true_pickable_atp_qty"] == 1250.0
        assert inv_items[0]["phantom_inventory_qty"] == 0.0


def test_issue8_tab3_interactive_column_mapper_ui(tmp_path, monkeypatch) -> None:
    """Covers #8: Tab 3 interactive column mapper maps arbitrary headers and commits to DuckDB."""
    from streamlit.testing.v1 import AppTest

    # Pure mapping-profile & duplicate-source guard helpers
    explicit_dup, dup_errors = build_interactive_explicit_mapping(
        ["Col A", "Col B"],
        {"po_number": "Col A", "internal_part_num": "Col A", "ordered_qty": UNMAPPED_COLUMN_LABEL},
    )
    assert len(dup_errors) == 1
    assert explicit_dup["Col B"] == ""

    profile_raw = build_mapping_profile(
        "WAREHOUSE_INVENTORY_LEDGER",
        {"Mat Code": "internal_part_num", "Free Stock": "wms_physical_counted_qty"},
        stock_bucket_mode="unrestricted_only",
    )
    parsed_profile = parse_mapping_profile(profile_raw, target_table="WAREHOUSE_INVENTORY_LEDGER")
    assert parsed_profile["stock_bucket_mode"] == "unrestricted_only"
    assert parsed_profile["explicit_mapping"]["Mat Code"] == "internal_part_num"

    # End-to-end Streamlit Tab 3 interactive file upload + column mapping override + import
    app_file = Path(__file__).resolve().parents[1] / "src" / "tonoplast" / "app" / "app.py"
    monkeypatch.setenv("DATA_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("TONOPLAST_DB_PATH", ":memory:")
    monkeypatch.setenv("TONOPLAST_DEMO_MODE", "false")
    reset_shared_clients()
    try:
        at = AppTest.from_file(str(app_file)).run(timeout=30)
        assert not at.exception

        at.selectbox(key="import_target_table").select("PURCHASE_ORDER_LINES").run(timeout=30)
        assert not at.exception

        custom_csv = b"Doc Ref,Part Code,Qty Ordered,Due Date\n0009901,000SKU1,300,20.11.2026\n"
        at.file_uploader(key="uploader_PURCHASE_ORDER_LINES").set_value(
            ("custom_orders.csv", custom_csv, "text/csv")
        ).run(timeout=30)
        assert not at.exception
        assert any("Map required column(s)" in err.value for err in at.error)

        po_boxes = [sb for sb in at.selectbox if sb.key and sb.key.endswith("_po_number")]
        part_boxes = [sb for sb in at.selectbox if sb.key and sb.key.endswith("_internal_part_num")]
        qty_boxes = [sb for sb in at.selectbox if sb.key and sb.key.endswith("_ordered_qty")]
        due_boxes = [sb for sb in at.selectbox if sb.key and sb.key.endswith("_promised_delivery_date")]
        assert po_boxes and part_boxes and qty_boxes and due_boxes

        po_boxes[0].select("Doc Ref")
        part_boxes[0].select("Part Code")
        qty_boxes[0].select("Qty Ordered")
        due_boxes[0].select("Due Date")
        at.run(timeout=30)
        assert not at.exception
        assert any("Validated 1 row(s)" in s.value for s in at.success)

        import_btns = [btn for btn in at.button if btn.key and btn.key.startswith("import_btn_PURCHASE_ORDER_LINES_")]
        assert len(import_btns) == 1
        import_btns[0].click().run(timeout=30)
        assert not at.exception

        from tonoplast.engine import get_shared_client

        client = get_shared_client(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False)
        rows = client.conn.execute(
            "SELECT po_number, internal_part_num, ordered_qty, CAST(promised_delivery_date AS VARCHAR) "
            "FROM tonoplast.PURCHASE_ORDER_LINES"
        ).fetchall()
        assert rows == [("0009901", "000SKU1", 300.0, "2026-11-20")]

        # Also test multi-sheet Excel + stock-bucket mode radio in WAREHOUSE_INVENTORY_LEDGER
        wb_buf = BytesIO()
        with pd.ExcelWriter(wb_buf, engine="openpyxl") as writer:
            pd.DataFrame([{"Info": "Readme"}]).to_excel(writer, sheet_name="00_UPLOAD_GUIDE", index=False)
            pd.DataFrame(
                [{"SKU_Code": "000SKU1", "Free_Stock": 400, "QA_Hold": 25}]
            ).to_excel(writer, sheet_name="Stock_Export", index=False)
        at.selectbox(key="import_target_table").select("WAREHOUSE_INVENTORY_LEDGER").run(timeout=30)
        at.file_uploader(key="uploader_WAREHOUSE_INVENTORY_LEDGER").set_value(
            ("sap_stock.xlsx", wb_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        ).run(timeout=30)
        assert not at.exception

        sku_boxes = [sb for sb in at.selectbox if sb.key and sb.key.endswith("_internal_part_num")]
        qty_inv_boxes = [sb for sb in at.selectbox if sb.key and sb.key.endswith("_wms_physical_counted_qty")]
        hold_boxes = [sb for sb in at.selectbox if sb.key and sb.key.endswith("_quality_hold_qty")]
        sku_boxes[0].select("SKU_Code")
        qty_inv_boxes[0].select("Free_Stock")
        hold_boxes[0].select("QA_Hold")
        bucket_radios = [r for r in at.radio if r.key and r.key.startswith("bucket_mode_WAREHOUSE_INVENTORY_LEDGER_")]
        assert len(bucket_radios) == 1
        bucket_radios[0].set_value("unrestricted_only")
        at.run(timeout=30)
        assert not at.exception

        inv_import_btns = [btn for btn in at.button if btn.key and btn.key.startswith("import_btn_WAREHOUSE_INVENTORY_LEDGER_")]
        assert len(inv_import_btns) == 1
        inv_import_btns[0].click().run(timeout=30)
        assert not at.exception

        inv_rows = client.conn.execute(
            "SELECT internal_part_num, wms_physical_counted_qty, quality_hold_qty "
            "FROM tonoplast.WAREHOUSE_INVENTORY_LEDGER"
        ).fetchall()
        assert inv_rows == [("000SKU1", 425.0, 25.0)]
    finally:
        reset_shared_clients()


def test_issue10_three_way_ap_reconciliation_end_to_end(tmp_path) -> None:
    """Covers #10: 3-way AP discrepancies (rate, qty, duplicate, short delivery) via demo, ingestion, API, and export."""
    # 1. Demo workspace matches exact reproducible Case Study numbers
    demo_api = create_app(data_dir=str(tmp_path / "demo"), db_path=":memory:", demo_mode=True, shared=False)
    with TestClient(demo_api) as client:
        r_sum = client.get("/api/v1/summary").json()
        ap_sum = r_sum["ap_summary"]
        assert ap_sum["invoice_line_count"] == 11
        assert ap_sum["flagged_invoice_count"] == 8
        assert ap_sum["clean_match_count"] == 3
        assert ap_sum["total_billed_amount"] == 32114000.0
        assert ap_sum["disputed_cash_amount"] == 9790500.0
        assert ap_sum["approved_payable_amount"] == 22323500.0
        assert ap_sum["duplicate_invoice_amount"] == 5700000.0
        assert ap_sum["rate_overcharge_amount"] == 680750.0
        assert ap_sum["qty_overbill_amount"] == 3224750.0
        assert ap_sum["unmatched_po_amount"] == 185000.0

        r_dup = client.get("/api/v1/ap-discrepancies?verdict=DUPLICATE_INVOICE").json()
        assert r_dup["count"] == 1
        assert r_dup["items"][0]["invoice_number"] == "VINV-2026-9003"
        assert r_dup["items"][0]["disputed_cash_amount"] == 5700000.0

        r_flagged = client.get("/api/v1/ap-discrepancies?flagged_only=true").json()
        assert r_flagged["count"] == 8
        verdicts = {row["ap_verdict"] for row in r_flagged["items"]}
        assert verdicts == {
            "DUPLICATE_INVOICE",
            "RATE_ABOVE_PO",
            "INVOICE_EXCEEDS_GRN",
            "UNMATCHED_PO",
            "SHORT_DELIVERY_VARIANCE",
        }

    # 2. Clean workspace upload of PO + ASN (BOX_100) + SUPPLIER_INVOICES with regional dates & UOM billing
    clean_api = create_app(data_dir=str(tmp_path / "clean"), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(clean_api) as client:
        item_csv = b"internal_part_num,part_description,base_uom\nSKU-A,Widget A,EA\n"
        po_csv = (
            b"po_number,line_number,internal_part_num,ordered_qty,ordered_uom,unit_price\n"
            b"PO-100,1,SKU-A,1000,EA,50.0\n"
            b"PO-100,2,SKU-A,1000,EA,50.0\n"
            b"PO-100,3,SKU-A,1000,EA,50.0\n"
        )
        asn_csv = (
            b"po_number_ref,po_line_number_ref,raw_supplier_sku,raw_shipped_qty,raw_shipped_uom,raw_eta_date\n"
            b"PO-100,1,SKU-A,8,BOX_100,2026-11-15\n"
            b"PO-100,2,SKU-A,8,BOX_100,2026-11-15\n"
            b"PO-100,3,SKU-A,8,BOX_100,2026-11-15\n"
        )
        inv_csv = (
            b"invoice_line_id,invoice_number,invoice_date,po_number_ref,po_line_number_ref,raw_supplier_sku,billed_qty,billed_uom,billed_unit_price\n"
            b"IL-1,INV-1,16.11.2026,PO-100,1,SKU-A,8,BOX_100,5000.0\n"
            b"IL-2,INV-2,16.11.2026,PO-100,2,SKU-A,1000,EA,50.0\n"
            b"IL-3,INV-3,16.11.2026,PO-100,3,SKU-A,800,EA,60.0\n"
            b"IL-4,INV-1,17.11.2026,PO-100,1,SKU-A,8,BOX_100,5000.0\n"
        )

        assert client.post("/api/v1/ingest/ITEM_MASTER", files={"file": ("items.csv", item_csv, "text/csv")}).status_code == 200
        assert client.post("/api/v1/ingest/PURCHASE_ORDER_LINES", files={"file": ("po.csv", po_csv, "text/csv")}).status_code == 200
        assert client.post("/api/v1/ingest/ASN_LINES_RAW", files={"file": ("asn.csv", asn_csv, "text/csv")}).status_code == 200

        r_inv_up = client.post("/api/v1/ingest/SUPPLIER_INVOICES", files={"file": ("inv.csv", inv_csv, "text/csv")})
        assert r_inv_up.status_code == 200
        assert r_inv_up.json()["rows_loaded"] == 4

        ap_res = client.get("/api/v1/ap-discrepancies").json()
        by_id = {row["invoice_line_id"]: row for row in ap_res["items"]}

        # IL-1: 8 BOX_100 @ 5000/BOX_100 = 800 EA @ 50/EA against 800 EA GRN (1000 PO open) -> SHORT_DELIVERY_VARIANCE, 0 disputed
        assert by_id["IL-1"]["harmonized_billed_qty"] == 800.0
        assert by_id["IL-1"]["effective_grn_received_qty"] == 800.0
        assert by_id["IL-1"]["effective_billed_unit_price"] == 50.0
        assert by_id["IL-1"]["disputed_cash_amount"] == 0.0
        assert by_id["IL-1"]["ap_verdict"] == "SHORT_DELIVERY_VARIANCE"

        # IL-2: billed 1000 EA vs 800 EA received -> 200 EA * 50 = 10,000 blocked
        assert by_id["IL-2"]["disputed_cash_amount"] == 10000.0
        assert by_id["IL-2"]["ap_verdict"] == "INVOICE_EXCEEDS_GRN"

        # IL-3: billed 800 EA @ 60 vs PO 50 -> 800 * 10 = 8,000 blocked
        assert by_id["IL-3"]["disputed_cash_amount"] == 8000.0
        assert by_id["IL-3"]["ap_verdict"] == "RATE_ABOVE_PO"

        # IL-4: duplicate of INV-1 -> 40,000 blocked
        assert by_id["IL-4"]["disputed_cash_amount"] == 40000.0
        assert by_id["IL-4"]["ap_verdict"] == "DUPLICATE_INVOICE"


def test_issue23_cumulative_split_invoice_and_unspecified_supplier_resolution() -> None:
    """Covers #23: cumulative split-invoice GRN capacity, non-consuming duplicates, UOM splits, and supplier lookup."""
    c = TonoplastClient(db_path=":memory:", demo_mode=False)
    try:
        c.bootstrap_schema_and_data()
        c.ingest_table(
            "SUPPLIER_MASTER",
            pd.DataFrame(
                [
                    {
                        "supplier_id": "SUP-1",
                        "supplier_name": "Acme Precision Castings",
                        "tier_level": "TIER_1",
                        "industrial_cluster": "WEST",
                        "state_code": "MH",
                        "integration_channel": "CSV",
                        "default_date_format": "YYYY-MM-DD",
                        "historical_otd_rate": 0.95,
                        "avg_lead_time_drift_days": 1.0,
                    },
                    {
                        "supplier_id": "SUP-2",
                        "supplier_name": "Bharat Forgings Ltd",
                        "tier_level": "TIER_2",
                        "industrial_cluster": "SOUTH",
                        "state_code": "TN",
                        "integration_channel": "CSV",
                        "default_date_format": "YYYY-MM-DD",
                        "historical_otd_rate": 0.92,
                        "avg_lead_time_drift_days": 1.5,
                    },
                ]
            ),
            persist_csv=False,
        )
        c.ingest_table(
            "ITEM_MASTER",
            pd.DataFrame(
                [
                    {
                        "internal_part_num": "SKU-A",
                        "part_description": "Widget A",
                        "part_category": "CAT",
                        "base_uom": "EA",
                        "standard_pack_size_ea": 1.0,
                        "unit_weight_kg": 1.0,
                        "standard_cost": 50.0,
                        "safety_stock_qty": 0.0,
                        "planned_lead_time_days": 7.0,
                        "criticality_class": "A",
                    }
                ]
            ),
            persist_csv=False,
        )
        c.ingest_table(
            "PURCHASE_ORDER_LINES",
            pd.DataFrame(
                [
                    # Line 1: split invoices straddling GRN capacity + rate overcharge (repro from #23)
                    {
                        "po_line_id": "PO-100-1",
                        "po_number": "PO-100",
                        "line_number": 1,
                        "supplier_id": "SUP-1",
                        "internal_part_num": "SKU-A",
                        "ordered_qty": 1000.0,
                        "ordered_uom": "EA",
                        "unit_price": 50.0,
                        "order_date": "2026-10-01",
                        "promised_delivery_date": "2026-10-12",
                        "po_line_status": "OPEN",
                    },
                    # Line 2: pure cumulative split overbilling (600 + 600 vs 1000 GRN)
                    {
                        "po_line_id": "PO-100-2",
                        "po_number": "PO-100",
                        "line_number": 2,
                        "supplier_id": "SUP-1",
                        "internal_part_num": "SKU-A",
                        "ordered_qty": 1000.0,
                        "ordered_uom": "EA",
                        "unit_price": 50.0,
                        "order_date": "2026-10-01",
                        "promised_delivery_date": "2026-10-12",
                        "po_line_status": "OPEN",
                    },
                    # Line 3: duplicate invoice must NOT consume GRN capacity for subsequent valid invoice
                    {
                        "po_line_id": "PO-100-3",
                        "po_number": "PO-100",
                        "line_number": 3,
                        "supplier_id": "SUP-1",
                        "internal_part_num": "SKU-A",
                        "ordered_qty": 1000.0,
                        "ordered_uom": "EA",
                        "unit_price": 50.0,
                        "order_date": "2026-10-01",
                        "promised_delivery_date": "2026-10-12",
                        "po_line_status": "OPEN",
                    },
                    # Line 4: multi-UOM split billing (6 BOX_100 = 600 EA + 500 EA = 1100 EA vs 1000 EA GRN)
                    {
                        "po_line_id": "PO-100-4",
                        "po_number": "PO-100",
                        "line_number": 4,
                        "supplier_id": "SUP-1",
                        "internal_part_num": "SKU-A",
                        "ordered_qty": 1000.0,
                        "ordered_uom": "EA",
                        "unit_price": 50.0,
                        "order_date": "2026-10-01",
                        "promised_delivery_date": "2026-10-12",
                        "po_line_status": "OPEN",
                    },
                    # Line 5: no ASN rows; split invoices mixing explicit grn_received_qty=1000 + None on same GRN-1
                    {
                        "po_line_id": "PO-100-5",
                        "po_number": "PO-100",
                        "line_number": 5,
                        "supplier_id": "SUP-1",
                        "internal_part_num": "SKU-A",
                        "ordered_qty": 1000.0,
                        "ordered_uom": "EA",
                        "unit_price": 50.0,
                        "order_date": "2026-10-01",
                        "promised_delivery_date": "2026-10-12",
                        "po_line_status": "OPEN",
                    },
                    # Line 6: no ASN rows; two partial invoices citing distinct GRN receipts (GRN-A: 600 + GRN-B: 400)
                    {
                        "po_line_id": "PO-100-6",
                        "po_number": "PO-100",
                        "line_number": 6,
                        "supplier_id": "SUP-1",
                        "internal_part_num": "SKU-A",
                        "ordered_qty": 1000.0,
                        "ordered_uom": "EA",
                        "unit_price": 50.0,
                        "order_date": "2026-10-01",
                        "promised_delivery_date": "2026-10-12",
                        "po_line_status": "OPEN",
                    },
                ]
            ),
            persist_csv=False,
        )
        c.ingest_table(
            "ASN_LINES_RAW",
            pd.DataFrame(
                [
                    {
                        "asn_line_id": f"ASN-{line}",
                        "asn_number": f"GRN-{line}",
                        "supplier_id": "SUP-1",
                        "po_number_ref": "PO-100",
                        "po_line_number_ref": line,
                        "raw_supplier_sku": "SKU-A",
                        "raw_shipped_qty": 1000.0,
                        "raw_shipped_uom": "EA",
                        "raw_shipment_date": "2026-10-10",
                        "raw_eta_date": "2026-10-12",
                        "carrier_name": "C",
                        "vehicle_lorry_no": "V",
                        "source_format": "CSV",
                        "legacy_etl_status": "ACCEPTED",
                        "anomaly_type": "CLEAN",
                        "ingested_at": pd.Timestamp("2026-10-10"),
                    }
                    for line in (1, 2, 3, 4)
                ]
            ),
            persist_csv=False,
        )

        # Omit supplier_id on matched PO rows so ingestion defaults it to UNSPECIFIED
        inv_raw = pd.DataFrame(
            [
                # Line 1: straddling qty + rate overcharge (800 @ 50, then 400 @ 60 vs 1000 GRN)
                {
                    "invoice_line_id": "IL-1",
                    "invoice_number": "INV-101",
                    "invoice_date": "2026-10-13",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 1,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 800,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                {
                    "invoice_line_id": "IL-2",
                    "invoice_number": "INV-102",
                    "invoice_date": "2026-10-14",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 1,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 400,
                    "billed_uom": "EA",
                    "billed_unit_price": 60.0,
                },
                # Line 2: 600 EA + 600 EA against 1000 EA GRN
                {
                    "invoice_line_id": "IL-3",
                    "invoice_number": "INV-201",
                    "invoice_date": "2026-10-13",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 2,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 600,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                {
                    "invoice_line_id": "IL-4",
                    "invoice_number": "INV-202",
                    "invoice_date": "2026-10-14",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 2,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 600,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                # Line 3: 600 EA + duplicate 600 EA + legitimate 400 EA = 1000 EA valid billed
                {
                    "invoice_line_id": "IL-5",
                    "invoice_number": "INV-301",
                    "invoice_date": "2026-10-13",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 3,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 600,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                {
                    "invoice_line_id": "IL-6",
                    "invoice_number": "INV-301",
                    "invoice_date": "2026-10-14",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 3,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 600,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                {
                    "invoice_line_id": "IL-7",
                    "invoice_number": "INV-302",
                    "invoice_date": "2026-10-15",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 3,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 400,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                # Line 4: multi-UOM split billing (6 BOX_100 + 500 EA = 1100 EA vs 1000 EA GRN)
                {
                    "invoice_line_id": "IL-8",
                    "invoice_number": "INV-401",
                    "invoice_date": "2026-10-13",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 4,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 6,
                    "billed_uom": "BOX_100",
                    "billed_unit_price": 5000.0,
                },
                {
                    "invoice_line_id": "IL-9",
                    "invoice_number": "INV-402",
                    "invoice_date": "2026-10-14",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 4,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 500,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                # Different suppliers submitting same invoice number on an unmatched PO must not collide as duplicate
                {
                    "invoice_line_id": "IL-10",
                    "invoice_number": "INV-999",
                    "invoice_date": "2026-10-15",
                    "supplier_id": "SUP-1",
                    "po_number_ref": "PO-UNKNOWN",
                    "po_line_number_ref": 1,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 10,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                {
                    "invoice_line_id": "IL-11",
                    "invoice_number": "INV-999",
                    "invoice_date": "2026-10-16",
                    "supplier_id": "SUP-2",
                    "po_number_ref": "PO-UNKNOWN",
                    "po_line_number_ref": 1,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 10,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                # Line 5: no ASN; explicit grn_received_qty=1000 on first invoice, None on second (same GRN-1)
                {
                    "invoice_line_id": "IL-12",
                    "invoice_number": "INV-501",
                    "invoice_date": "2026-10-13",
                    "supplier_id": "unspecified",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 5,
                    "grn_number_ref": "GRN-1",
                    "grn_received_qty": 1000.0,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 600,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                {
                    "invoice_line_id": "IL-13",
                    "invoice_number": "INV-502",
                    "invoice_date": "2026-10-14",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 5,
                    "grn_number_ref": "GRN-1",
                    "grn_received_qty": None,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 400,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                # Line 6: no ASN; two partial invoices citing distinct GRNs (GRN-A: 600 + GRN-B: 400 = 1000 EA)
                {
                    "invoice_line_id": "IL-14",
                    "invoice_number": "INV-601",
                    "invoice_date": "2026-10-13",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 6,
                    "grn_number_ref": "GRN-A",
                    "grn_received_qty": 600.0,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 600,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
                {
                    "invoice_line_id": "IL-15",
                    "invoice_number": "INV-602",
                    "invoice_date": "2026-10-14",
                    "po_number_ref": "PO-100",
                    "po_line_number_ref": 6,
                    "grn_number_ref": "GRN-B",
                    "grn_received_qty": 400.0,
                    "raw_supplier_sku": "SKU-A",
                    "billed_qty": 400,
                    "billed_uom": "EA",
                    "billed_unit_price": 50.0,
                },
            ]
        )
        rep = validate_and_prepare_table(inv_raw, "SUPPLIER_INVOICES")
        c.ingest_table("SUPPLIER_INVOICES", rep.dataframe, persist_csv=False)
        ap = c.compute_analytical_marts()["ap_reconciliation_mart"]
        by_id = {row["invoice_line_id"]: row for row in ap.to_dict(orient="records")}

        # Supplier name resolved from SUPPLIER_MASTER despite UNSPECIFIED default on ingestion
        assert by_id["IL-1"]["supplier_id"] == "SUP-1"
        assert by_id["IL-1"]["supplier_name"] == "Acme Precision Castings"
        assert by_id["IL-2"]["supplier_name"] == "Acme Precision Castings"

        # Line 1: straddling rate + qty overcharge
        assert by_id["IL-1"]["ap_verdict"] == "CLEAN_3WAY_MATCH"
        assert by_id["IL-1"]["disputed_cash_amount"] == 0.0
        assert by_id["IL-2"]["remaining_grn_qty"] == 200.0
        assert by_id["IL-2"]["covered_grn_qty"] == 200.0
        assert by_id["IL-2"]["excess_billed_qty"] == 200.0
        assert by_id["IL-2"]["qty_overbill_amount"] == 12000.0
        assert by_id["IL-2"]["rate_overcharge_amount"] == 2000.0
        assert by_id["IL-2"]["disputed_cash_amount"] == 14000.0
        assert by_id["IL-2"]["approved_payable_amount"] == 10000.0

        # Line 2: cumulative split overbilling
        assert by_id["IL-3"]["ap_verdict"] == "CLEAN_3WAY_MATCH"
        assert by_id["IL-4"]["excess_billed_qty"] == 200.0
        assert by_id["IL-4"]["qty_overbill_amount"] == 10000.0
        assert by_id["IL-4"]["ap_verdict"] == "INVOICE_EXCEEDS_GRN"

        # Line 3: duplicate does not consume GRN capacity
        assert by_id["IL-5"]["ap_verdict"] == "CLEAN_3WAY_MATCH"
        assert by_id["IL-6"]["ap_verdict"] == "DUPLICATE_INVOICE"
        assert by_id["IL-6"]["disputed_cash_amount"] == 30000.0
        assert by_id["IL-7"]["remaining_grn_qty"] == 400.0
        assert by_id["IL-7"]["excess_billed_qty"] == 0.0
        assert by_id["IL-7"]["disputed_cash_amount"] == 0.0
        assert by_id["IL-7"]["ap_verdict"] == "CLEAN_3WAY_MATCH"

        # Line 4: multi-UOM partial billing
        assert by_id["IL-8"]["harmonized_billed_qty"] == 600.0
        assert by_id["IL-8"]["ap_verdict"] == "CLEAN_3WAY_MATCH"
        assert by_id["IL-9"]["remaining_grn_qty"] == 400.0
        assert by_id["IL-9"]["excess_billed_qty"] == 100.0
        assert by_id["IL-9"]["qty_overbill_amount"] == 5000.0
        assert by_id["IL-9"]["ap_verdict"] == "INVOICE_EXCEEDS_GRN"

        # Distinct suppliers on unmatched PO do not falsely collide as DUPLICATE_INVOICE
        assert by_id["IL-10"]["ap_verdict"] == "UNMATCHED_PO"
        assert by_id["IL-11"]["ap_verdict"] == "UNMATCHED_PO"
        assert by_id["IL-11"]["supplier_name"] == "Bharat Forgings Ltd"

        # Line 5: mixed explicit grn_received_qty=1000 + None on same GRN-1, plus lowercase 'unspecified'
        assert by_id["IL-12"]["supplier_id"] == "SUP-1"
        assert by_id["IL-12"]["supplier_name"] == "Acme Precision Castings"
        assert by_id["IL-12"]["effective_grn_received_qty"] == 1000.0
        assert by_id["IL-12"]["ap_verdict"] == "CLEAN_3WAY_MATCH"
        assert by_id["IL-13"]["effective_grn_received_qty"] == 1000.0
        assert by_id["IL-13"]["remaining_grn_qty"] == 400.0
        assert by_id["IL-13"]["disputed_cash_amount"] == 0.0
        assert by_id["IL-13"]["ap_verdict"] == "CLEAN_3WAY_MATCH"

        # Line 6: distinct per-GRN explicit receipts (GRN-A: 600 + GRN-B: 400 = 1000 EA on 1000 EA PO)
        assert by_id["IL-14"]["effective_grn_received_qty"] == 1000.0
        assert by_id["IL-14"]["short_delivery_qty"] == 0.0
        assert by_id["IL-14"]["disputed_cash_amount"] == 0.0
        assert by_id["IL-14"]["ap_verdict"] == "CLEAN_3WAY_MATCH"
        assert by_id["IL-15"]["effective_grn_received_qty"] == 1000.0
        assert by_id["IL-15"]["remaining_grn_qty"] == 400.0
        assert by_id["IL-15"]["short_delivery_qty"] == 0.0
        assert by_id["IL-15"]["disputed_cash_amount"] == 0.0
        assert by_id["IL-15"]["ap_verdict"] == "CLEAN_3WAY_MATCH"
    finally:
        c.close()
