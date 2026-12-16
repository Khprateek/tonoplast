"""Core Harmonization, DuckDB SQL Views, Multi-Level BOM & Scale Benchmark Tests."""

from __future__ import annotations

from datetime import date
import pandas as pd
import pytest

from tonoplast.engine import (
    DatabaseBootstrapError,
    DatabaseWriteError,
    TonoplastClient,
    domain_config,
)
from tonoplast.engine.harmonizer import (
    REASON_CODE_TAXONOMY,
    UOM_SYNONYM_MAP,
    build_ngram_inverted_index,
    extract_adaptive_ngrams,
    jaro_winkler_similarity,
    normalize_uom_quantity,
    parse_asn_date,
    resolve_supplier_sku,
)
from tonoplast.engine.plugins import PluginRegistry, TenantContext


def test_uom_normalization_pack_and_weight_inversions() -> None:
    assert normalize_uom_quantity(22.0, "BOX_100", "EA") == 2200.0
    assert normalize_uom_quantity(26.0, "BAG_250", "EA") == 6500.0
    assert normalize_uom_quantity(12.0, "CRATE_50", "EA") == 600.0
    assert normalize_uom_quantity(3.15, "MT", "KG") == 3150.0
    assert normalize_uom_quantity(3.312, "MT", "EA", unit_weight_kg=18.4) == 180.0
    assert normalize_uom_quantity(500.0, "G", "KG") == 0.5
    assert normalize_uom_quantity(25.0, "NOS", "EA") == 25.0
    assert normalize_uom_quantity(10.0, "BOX", "EA", pack_size_ea=1.0) == 1000.0
    assert normalize_uom_quantity(1000.0, "KGS", "MT") == 1.0
    assert normalize_uom_quantity(500.0, "GMS", "KG") == 0.5
    assert normalize_uom_quantity(5.0, "SETS", "EA") == 5.0
    assert normalize_uom_quantity(10.0, "BOX-100", "EA") == 1000.0
    assert normalize_uom_quantity(4.0, "PK_50", "EA") == 200.0
    assert normalize_uom_quantity(2.0, "CRATE/40", "EA") == 80.0
    assert normalize_uom_quantity("1,200.50", "EA", "EA") == 1200.5
    assert normalize_uom_quantity(-50.0, "EA", "EA") == 0.0
    assert normalize_uom_quantity(10.0, "DZN", "EA") == 120.0
    assert normalize_uom_quantity(2.0, "GROSS", "EA") == 288.0
    assert normalize_uom_quantity(50.0, "PAIR", "EA") == 100.0
    assert normalize_uom_quantity(2.0, "CASE_24", "KG", unit_weight_kg=0) == 0.0
    assert normalize_uom_quantity(2.0, "CASE_24", "KG", unit_weight_kg=None) == 0.0


def test_supplier_sku_drift_and_jaro_winkler_resolution() -> None:
    sample_catalog = {
        "6204ZZ": "ENG-BRG-6204-01",
        "FBD6204ZZ": "ENG-BRG-6204-01",
    }
    sku, method, conf = resolve_supplier_sku("6204ZZ", "ENG-BRG-6204-01", catalog_map=sample_catalog)
    assert sku == "ENG-BRG-6204-01"
    assert method == "VENDOR_CATALOG_ALIAS"
    assert conf >= 0.90

    sku_h, method_h, _ = resolve_supplier_sku("ENGGSKMLS06", "ENG-GSK-MLS-06")
    assert sku_h == "ENG-GSK-MLS-06"
    assert method_h == "HYPHEN_NORMALIZED"

    assert jaro_winkler_similarity("FBD6204Z", "FBD6204ZZ") >= 0.90
    sku_jw, method_jw, conf_jw = resolve_supplier_sku("FBD6204Z", None, catalog_map=sample_catalog)
    assert sku_jw == "ENG-BRG-6204-01"
    assert method_jw == "JARO_WINKLER_FUZZY"
    assert conf_jw >= 0.85

    sku_rev, method_rev, conf_rev = resolve_supplier_sku("ENG-CRK-42CR-02", "ENG-CRK-42CR-01")
    assert sku_rev == "ENG-CRK-42CR-02"
    assert method_rev == "REVISION_MISMATCH_SUSPECTED"
    assert conf_rev < 0.85

    _, _, conf_zpad = resolve_supplier_sku("ENG-CRK-42CR-1", "ENG-CRK-42CR-01")
    assert conf_zpad >= 0.80

    sku_trans, method_trans, conf_trans = resolve_supplier_sku("ENG-BRG-6240-01", "ENG-BRG-6204-01")
    assert sku_trans == "ENG-BRG-6240-01"
    assert method_trans == "NUMERIC_TRANSPOSITION_SUSPECTED"
    assert conf_trans < 0.70

    sku_m12, method_m12, conf_m12 = resolve_supplier_sku("FAST-12-M", "FAST-06-M")
    assert sku_m12 == "FAST-12-M"
    assert method_m12 == "UNRESOLVED"
    assert conf_m12 == 0.0

    sku_crk, _, conf_crk = resolve_supplier_sku("ENGCRK42CRMO", "ENG-CRK-42CR-01")
    assert sku_crk == "ENG-CRK-42CR-01"
    assert conf_crk >= 0.80

    sku_vndr, method_vndr, conf_vndr = resolve_supplier_sku("VNDR-ENG-BRG-6204-01", "ENG-BRG-6204-01")
    assert sku_vndr == "ENG-BRG-6204-01"
    assert method_vndr == "VENDOR_PREFIX_STRIPPED"
    assert conf_vndr >= 0.95


def test_clean_workspace_does_not_leak_demo_sku_aliases(tmp_path) -> None:
    """Core harmonizer must stay company-agnostic and not resolve sample auto-plant SKUs without a catalog."""
    sku, method, conf = resolve_supplier_sku("6204ZZ", None)
    assert sku == "6204ZZ"
    assert method == "UNRESOLVED"
    assert conf == 0.0

    # Completely unrelated SKU against an open PO part number must stay UNRESOLVED rather than silently matching
    bad_sku, bad_method, bad_conf = resolve_supplier_sku("TOTALLY-WRONG-WIDGET", "ENG-CRD-42CR-04")
    assert bad_sku == "TOTALLY-WRONG-WIDGET"
    assert bad_method == "UNRESOLVED"
    assert bad_conf == 0.0

    clean_client = TonoplastClient(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False)
    clean_client.ingest_table(
        "ASN_LINES_RAW",
        pd.DataFrame(
            [
                {
                    "asn_line_id": "ASN-CLEAN-1",
                    "asn_number": "ASN-1",
                    "supplier_id": "SUP-A",
                    "po_number_ref": "PO-999",
                    "po_line_number_ref": 1,
                    "raw_supplier_sku": "6204ZZ",
                    "raw_shipped_qty": 10.0,
                    "raw_shipped_uom": "EA",
                    "raw_shipment_date": "2026-10-10",
                    "raw_eta_date": "2026-10-12",
                    "carrier_name": "Carrier",
                    "vehicle_lorry_no": "N/A",
                    "source_format": "CSV_UPLOAD",
                    "legacy_etl_status": "PENDING_RECON",
                    "anomaly_type": "SUPPLIER_DISPATCH_UPLOAD",
                    "ingested_at": pd.Timestamp.now(),
                }
            ]
        ),
        persist_csv=False,
    )
    marts = clean_client.compute_analytical_marts()
    row = marts["asn_lineage_mart"].iloc[0]
    assert row["resolved_part_num"] == "6204ZZ"
    assert row["sku_match_method"] == "UNRESOLVED"
    clean_client.close()


def test_adaptive_ngram_prefiltering_and_safety_fallback() -> None:
    m6_ngrams = extract_adaptive_ngrams("M6")
    assert "^M" in m6_ngrams
    assert "M6" in m6_ngrams
    assert "6$" in m6_ngrams

    brg_ngrams = extract_adaptive_ngrams("6204ZZ")
    assert {"620", "204", "04Z", "4ZZ", "^6", "Z$"}.issubset(brg_ngrams)

    catalog = {"6204ZZ": "ENG-BRG-6204-01", "FBD6204ZZ": "ENG-BRG-6204-01", "M6": "FAST-06-M"}
    idx = build_ngram_inverted_index(catalog)
    assert "6204ZZ" in idx["620"]
    assert "M6" in idx["^M"]

    sku_fast, method_fast, conf_fast = resolve_supplier_sku("FBD6204Z", None, catalog_map=catalog)
    assert sku_fast == "ENG-BRG-6204-01"
    assert method_fast == "JARO_WINKLER_FUZZY"
    assert conf_fast >= 0.85

    sku_unseen, method_unseen, conf_unseen = resolve_supplier_sku("TOTALLY-UNSEEN-PART-XYZ", None, catalog_map=catalog)
    assert sku_unseen == "TOTALLY-UNSEEN-PART-XYZ"
    assert method_unseen == "UNRESOLVED"
    assert conf_unseen == 0.00


def test_multiformat_date_parsing() -> None:
    assert parse_asn_date("12/10/2026", "DD/MM/YYYY") == date(2026, 10, 12)
    assert parse_asn_date("10/12/2026", "MM/DD/YYYY") == date(2026, 10, 12)
    assert parse_asn_date("2026-10-12", "YYYY-MM-DD") == date(2026, 10, 12)
    assert parse_asn_date("2026.10.24") == date(2026, 10, 24)
    assert parse_asn_date("24.10.2026", "DD/MM/YYYY") == date(2026, 10, 24)
    assert parse_asn_date("20261024") == date(2026, 10, 24)
    assert parse_asn_date("2026-10-24 14:30:00") == date(2026, 10, 24)
    assert parse_asn_date("2026-10-24T08:00:00Z") == date(2026, 10, 24)
    assert parse_asn_date("46307") == date(2026, 10, 12)
    assert parse_asn_date("12/10/26", "DD/MM/YYYY") == date(2026, 10, 12)
    assert parse_asn_date("12 Oct 2026") == date(2026, 10, 12)
    assert parse_asn_date("1765756800") == date(2025, 12, 15)
    assert parse_asn_date("1792800000") == date(2026, 10, 24)
    assert parse_asn_date("1800000000") == date(2027, 1, 15)
    assert parse_asn_date("9876543210") is None
    assert parse_asn_date("123456789") is None
    assert parse_asn_date("garbage") is None
    assert parse_asn_date("") is None
    assert parse_asn_date("invalid-date-string") is None


def test_uom_normalization_subtier_pack_aliases() -> None:
    # Pack notations from sub-tier supplier spreadsheets (underscore, hyphen, slash, space).
    assert normalize_uom_quantity(2.0, "CASE_24", "EA") == 48.0
    assert normalize_uom_quantity(3.0, "PKT_12", "EA") == 36.0
    assert normalize_uom_quantity(1.0, "CTN_50", "EA") == 50.0
    assert normalize_uom_quantity(2.0, "CASE-24", "EA") == 48.0
    assert normalize_uom_quantity(2.0, "CASE/24", "EA") == 48.0
    assert normalize_uom_quantity(2.0, "CASE 24", "EA") == 48.0
    assert normalize_uom_quantity(3.0, "PKT-12", "EA") == 36.0
    assert normalize_uom_quantity(1.0, "CTN/50", "EA") == 50.0
    assert normalize_uom_quantity(1.0, "CTN 50", "EA") == 50.0
    # Plural / spelled-out pack tokens and EA synonym targets.
    assert normalize_uom_quantity(2.0, "CASES_24", "EA") == 48.0
    assert normalize_uom_quantity(2.0, "CARTON_50", "EA") == 100.0
    assert normalize_uom_quantity(2.0, "PACKET_12", "EA") == 24.0
    assert normalize_uom_quantity(2.0, "CASE_24", "PCS") == 48.0
    assert normalize_uom_quantity(2.0, "case_24", "ea") == 48.0
    # Delimiterless pack strings (e.g. CS100 from the issue template) and PALLETS/PKS.
    assert normalize_uom_quantity(1.0, "CS100", "EA") == 100.0
    assert normalize_uom_quantity(2.0, "CS24", "EA") == 48.0
    assert normalize_uom_quantity(1.0, "BOX100", "EA") == 100.0
    assert normalize_uom_quantity(3.0, "PKT12", "EA") == 36.0
    assert normalize_uom_quantity(1.0, "CTN50", "EA") == 50.0
    assert normalize_uom_quantity(2.0, "PKS50", "EA") == 100.0
    assert normalize_uom_quantity(1.0, "PALLETS48", "EA") == 48.0
    assert normalize_uom_quantity(2.0, "PALLETS_48", "EA") == 96.0
    assert normalize_uom_quantity(1.0, "CS100", "KG", unit_weight_kg=0.5) == 50.0
    # Bare pack tokens scale by pack_size_ea, mirroring the BOX fallback.
    assert normalize_uom_quantity(2.0, "CASE", "EA", pack_size_ea=24.0) == 48.0
    assert normalize_uom_quantity(2.0, "PKT", "EA", pack_size_ea=12.0) == 24.0
    assert normalize_uom_quantity(2.0, "CTN", "EA", pack_size_ea=50.0) == 100.0
    assert normalize_uom_quantity(2.0, "CARTON", "EA", pack_size_ea=50.0) == 100.0
    assert normalize_uom_quantity(2.0, "PKS", "EA", pack_size_ea=50.0) == 100.0
    assert normalize_uom_quantity(2.0, "PALLETS", "EA", pack_size_ea=48.0) == 96.0
    # Default pack_size_ea=1.0 is "unknown" -> 100.0 fallback, aligned for EA and KG.
    assert normalize_uom_quantity(1.0, "CASE", "EA", pack_size_ea=1.0) == 100.0
    assert normalize_uom_quantity(2.0, "CASE", "EA", pack_size_ea=1.0) == 200.0
    assert normalize_uom_quantity(2.0, "CASE", "KG", pack_size_ea=1.0, unit_weight_kg=0.5) == 100.0
    assert normalize_uom_quantity(1.0, "CASE", "KG", unit_weight_kg=0.5) == 50.0
    # Pack to weight: qty * pack count * unit weight.
    assert normalize_uom_quantity(2.0, "CASE_24", "KG", unit_weight_kg=0.5) == 24.0
    assert normalize_uom_quantity(2.0, "CASE", "KG", pack_size_ea=24.0, unit_weight_kg=0.5) == 24.0
    assert normalize_uom_quantity(1.0, "CTN_50", "KG", unit_weight_kg=0.5) == 25.0
    # Synonym map canonicalizes pack tokens; canonical tokens use .get fallback (no identity entries).
    assert "CASE" not in UOM_SYNONYM_MAP
    assert UOM_SYNONYM_MAP.get("CASE", "CASE") == "CASE"
    assert UOM_SYNONYM_MAP["CASES"] == "CASE"
    assert "CTN" not in UOM_SYNONYM_MAP
    assert UOM_SYNONYM_MAP.get("CTN", "CTN") == "CTN"
    assert UOM_SYNONYM_MAP["CARTON"] == "CTN"
    assert "PKT" not in UOM_SYNONYM_MAP
    assert UOM_SYNONYM_MAP.get("PKT", "PKT") == "PKT"
    assert UOM_SYNONYM_MAP["PACKET"] == "PKT"
    assert UOM_SYNONYM_MAP["PALLETS"] == "PALLET"
    assert UOM_SYNONYM_MAP["PKS"] == "PK"


def test_multiformat_regional_date_parsing_dot_hyphen() -> None:
    # EU dot and hyphen formats (day first).
    assert parse_asn_date("12.10.2026", "DD.MM.YYYY") == date(2026, 10, 12)
    assert parse_asn_date("12-10-2026", "DD-MM-YYYY") == date(2026, 10, 12)
    assert parse_asn_date("12.10.26", "DD.MM.YY") == date(2026, 10, 12)
    assert parse_asn_date("12-10-26", "DD-MM-YY") == date(2026, 10, 12)
    # US dot and hyphen formats (month first), including two-digit years.
    assert parse_asn_date("10.12.2026", "MM.DD.YYYY") == date(2026, 10, 12)
    assert parse_asn_date("10-12-2026", "MM-DD-YYYY") == date(2026, 10, 12)
    assert parse_asn_date("10.12.26", "MM.DD.YYYY") == date(2026, 10, 12)
    assert parse_asn_date("10.12.26", "MM.DD.YY") == date(2026, 10, 12)
    assert parse_asn_date("10-12-26", "MM-DD-YYYY") == date(2026, 10, 12)
    assert parse_asn_date("10-12-26", "MM-DD-YY") == date(2026, 10, 12)
    assert parse_asn_date("10/12/26", "MM/DD/YY") == date(2026, 10, 12)
    assert parse_asn_date("12/10/26", "DD/MM/YY") == date(2026, 10, 12)
    # Supplier format separator may differ from the separator in the sheet.
    assert parse_asn_date("10.12.2026", "MM-DD-YYYY") == date(2026, 10, 12)
    assert parse_asn_date("12-10-2026", "DD.MM.YYYY") == date(2026, 10, 12)
    # Unambiguous components override the preferred order.
    assert parse_asn_date("13.10.2026", "MM.DD.YYYY") == date(2026, 10, 13)
    assert parse_asn_date("10.13.2026", "DD.MM.YYYY") == date(2026, 10, 13)
    assert parse_asn_date("2026.10.12", "YYYY.MM.DD") == date(2026, 10, 12)
    # Named-month EU/US variants with dot/hyphen/space separators.
    assert parse_asn_date("12-October-2026") == date(2026, 10, 12)
    assert parse_asn_date("12.October.2026") == date(2026, 10, 12)
    assert parse_asn_date("12. Oct 2026") == date(2026, 10, 12)
    assert parse_asn_date("Oct 12, 2026") == date(2026, 10, 12)
    assert parse_asn_date("October 12, 2026") == date(2026, 10, 12)
    assert parse_asn_date("Oct-12-2026") == date(2026, 10, 12)
    # Invalid regional dates stay rejected.
    assert parse_asn_date("31.02.2026", "DD.MM.YYYY") is None
    assert parse_asn_date("02.31.2026", "MM.DD.YYYY") is None
    assert parse_asn_date("31-02-2026", "DD-MM-YYYY") is None


def test_blast_radius_analytical_marts(tmp_path) -> None:
    client = TonoplastClient(data_dir=str(tmp_path))
    marts = client.compute_analytical_marts()

    assert marts["engine_mode"] == "DUCKDB_EMBEDDED"
    assert marts["compute_source"] == "DUCKDB_VIEWS"

    inv_df = marts["inventory_mart"]
    assert (inv_df["phantom_inventory_qty"] >= 0).all()
    assert inv_df["phantom_inventory_value"].sum() > 0

    triage_df = marts["triage_queue"]
    assert len(triage_df) >= 10
    verdicts = set(triage_df["operational_verdict"].unique())
    assert {"CRITICAL_SHORT_SHIPMENT_EXPOSED", "FALSE_STARVATION_CLEARED_BY_UDF", "DUPLICATE_PAYLOAD_SUPPRESSED"}.issubset(verdicts)

    initial_net_risk = float(marts["bom_risk_mart"]["revenue_at_risk_net"].sum())
    assert initial_net_risk == pytest.approx(52_905_000.0, abs=0.01)

    client.approve_harmonization_override(
        asn_line_id="ASN-L-9011",
        resolved_part_num="AXL-HUB-DUC-14",
        normalized_qty=600.0,
        normalized_uom="EA",
        normalized_eta_date="2026-10-12",
        action="EXPEDITED_SHORTFALL_COVERED",
    )
    updated_marts = client.compute_analytical_marts()
    updated_net_risk = float(updated_marts["bom_risk_mart"]["revenue_at_risk_net"].sum())
    assert updated_net_risk < initial_net_risk

    client.reset_planner_overrides()
    reset_marts = client.compute_analytical_marts()
    assert float(reset_marts["bom_risk_mart"]["revenue_at_risk_net"].sum()) == initial_net_risk
    client.close()


def test_multilevel_recursive_bom_explosion(tmp_path) -> None:
    """Verifies recursive Level-2 BOM expansion (BOM-501: ENG-CRD-42CR-04 -> RAW-STL-42CR-B)."""
    client = TonoplastClient(data_dir=str(tmp_path))
    marts = client.compute_analytical_marts()
    bom_df = marts["bom_risk_mart"]
    lvl2_rows = bom_df[(bom_df["component_part_num"] == "RAW-STL-42CR-B") & (bom_df["bom_level"] == 2)]
    assert len(lvl2_rows) == 1
    assert lvl2_rows.iloc[0]["assembly_line_id"] == "LINE-01-EURO6"
    # 450 units * 6.0 conrods/unit * 1.005 scrap * 2.4 kg/conrod * 1.08 scrap = 7033.39 kg
    assert float(lvl2_rows.iloc[0]["gross_required_qty"]) == pytest.approx(7033.39, abs=0.05)
    client.close()


def test_cryptographic_audit_trail_and_rollback(tmp_path) -> None:
    client = TonoplastClient(data_dir=str(tmp_path))
    marts = client.compute_analytical_marts()
    initial_net_risk = float(marts["bom_risk_mart"]["revenue_at_risk_net"].sum())

    client.approve_harmonization_override(
        asn_line_id="ASN-L-9011",
        resolved_part_num="AXL-HUB-DUC-14",
        normalized_qty=600.0,
        normalized_uom="EA",
        normalized_eta_date="2026-10-12",
        action="EXPEDITED_SHORTFALL_COVERED",
        user="test_operator_1",
    )

    audit_df, chain_valid = client.get_verified_audit_ledger()
    assert chain_valid is True
    assert len(audit_df) >= 1
    latest_evt = audit_df.iloc[-1]
    assert latest_evt["event_type"] == "OVERRIDE_APPROVED"
    assert latest_evt["asn_line_id"] == "ASN-L-9011"
    assert bool(latest_evt["chain_verified"]) is True

    client.revert_planner_override("ASN-L-9011", user="test_operator_1")
    reverted_marts = client.compute_analytical_marts()
    assert float(reverted_marts["bom_risk_mart"]["revenue_at_risk_net"].sum()) == initial_net_risk

    audit_df_after, chain_valid_after = client.get_verified_audit_ledger()
    assert chain_valid_after is True
    assert len(audit_df_after) >= 2
    revert_evt = audit_df_after.iloc[-1]
    assert revert_evt["event_type"] == "OVERRIDE_REVERTED"
    assert revert_evt["prev_hash"] == latest_evt["sha256_hash"]
    assert bool(revert_evt["chain_verified"]) is True
    client.close()


def test_exposure_summary_and_downtime_cost_engine(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("TONOPLAST_FREIGHT_BASE", raising=False)
    monkeypatch.delenv("TONOPLAST_FREIGHT_PER_KG", raising=False)
    client = TonoplastClient(data_dir=str(tmp_path / "default_freight"))
    marts = client.compute_analytical_marts()

    summary = marts["financial_roi_mart"]
    assert summary["net_exposure"] > 50_000_000.0
    assert summary["plant_idle_cost"] > 20_000_000.0
    assert summary["total_stoppage_exposure"] > 75_000_000.0
    assert summary["estimated_expedite_cost"] == 0.0
    assert summary["contribution_margin_at_risk"] == pytest.approx(
        summary["net_exposure"] * domain_config.EBITDA_MARGIN_RATIO, abs=0.01
    )
    assert summary["unrecoverable_stoppage_exposure"] == pytest.approx(
        summary["plant_idle_cost"] + summary["contribution_margin_at_risk"], abs=0.01
    )
    client.close()

    # Optional freight tariffs apply only when explicitly configured
    monkeypatch.setenv("TONOPLAST_FREIGHT_BASE", "1500")
    monkeypatch.setenv("TONOPLAST_FREIGHT_PER_KG", "2.5")
    client_with_freight = TonoplastClient(data_dir=str(tmp_path / "with_freight"))
    summary_with_freight = client_with_freight.compute_analytical_marts()["financial_roi_mart"]
    assert summary_with_freight["estimated_expedite_cost"] > 0.0
    client_with_freight.close()


def test_multiline_po_cartesian_join_isolation(tmp_path) -> None:
    client = TonoplastClient(data_dir=str(tmp_path))
    client.ensure_data_loaded()

    client.tables["PURCHASE_ORDER_LINES"] = pd.DataFrame(
        [
            {
                "po_line_id": "PO-LINE-M99-1",
                "po_number": "PO-2026-MULTI-99",
                "line_number": 1,
                "supplier_id": "SUP-T2-202",
                "internal_part_num": "ENG-CRD-42CR-04",
                "ordered_qty": 100.0,
                "ordered_uom": "EA",
                "unit_price": 420.0,
                "order_date": "2026-10-01",
                "promised_delivery_date": "2026-10-12",
                "po_line_status": "OPEN",
            },
            {
                "po_line_id": "PO-LINE-M99-2",
                "po_number": "PO-2026-MULTI-99",
                "line_number": 2,
                "supplier_id": "SUP-T2-202",
                "internal_part_num": "ENG-BLT-M12-109",
                "ordered_qty": 500.0,
                "ordered_uom": "EA",
                "unit_price": 45.0,
                "order_date": "2026-10-01",
                "promised_delivery_date": "2026-10-12",
                "po_line_status": "OPEN",
            },
        ]
    )
    client.tables["ASN_LINES_RAW"] = pd.DataFrame(
        [
            {
                "asn_line_id": "ASN-TEST-M99-01",
                "asn_number": "ASN-M99-01",
                "supplier_id": "SUP-T2-202",
                "po_number_ref": "PO-2026-MULTI-99",
                "po_line_number_ref": 1,
                "raw_supplier_sku": "ENG-CRD-42CR-04",
                "raw_shipped_qty": 100.0,
                "raw_shipped_uom": "EA",
                "raw_shipment_date": "2026-10-11",
                "raw_eta_date": "2026-10-12",
                "carrier_name": "Express Logistics",
                "vehicle_lorry_no": "MH-12-AB-1234",
                "source_format": "AS2_EDI",
                "legacy_etl_status": "ACCEPTED",
                "anomaly_type": "CLEAN",
                "ingested_at": pd.Timestamp.now(),
            }
        ]
    )

    marts = client.compute_analytical_marts()
    risk_df = marts["bom_risk_mart"]

    conrod_risk = risk_df[risk_df["component_part_num"] == "ENG-CRD-42CR-04"]
    assert conrod_risk["harmonized_total_available_qty"].iloc[0] == conrod_risk["true_pickable_atp_qty"].iloc[0] + 100.0

    bolt_risk = risk_df[risk_df["component_part_num"] == "ENG-BLT-M12-109"]
    assert bolt_risk["harmonized_total_available_qty"].iloc[0] == bolt_risk["true_pickable_atp_qty"].iloc[0]
    client.close()


def test_dynamic_supplier_catalog_cross_ref_table(tmp_path) -> None:
    client = TonoplastClient(data_dir=str(tmp_path))
    client.ensure_data_loaded()

    xref_df = client.tables["SUPPLIER_CATALOG_CROSS_REF"]
    new_cross_ref = pd.DataFrame(
        [
            {
                "cross_ref_id": "XREF-TEST-999",
                "supplier_id": "SUP-T2-206",
                "supplier_part_num": "PNU-INJ-2200-MAX",
                "clean_supplier_part_num": "PNUINJ2200MAX",
                "internal_part_num": "ENG-INJ-PZO-22",
                "mapping_confidence": 0.98,
                "is_active": True,
                "effective_date": "2026-10-01",
            }
        ]
    )
    client.tables["SUPPLIER_CATALOG_CROSS_REF"] = pd.concat([xref_df, new_cross_ref], ignore_index=True)
    client.tables["ASN_LINES_RAW"] = pd.DataFrame(
        [
            {
                "asn_line_id": "ASN-XREF-TEST-01",
                "asn_number": "ASN-XREF-01",
                "supplier_id": "SUP-T2-206",
                "po_number_ref": "PO-2026-8806",
                "po_line_number_ref": 1,
                "raw_supplier_sku": "PNU-INJ-2200-MAX",
                "raw_shipped_qty": 400.0,
                "raw_shipped_uom": "EA",
                "raw_shipment_date": "2026-10-10",
                "raw_eta_date": "2026-10-12",
                "carrier_name": "Express Logistics",
                "vehicle_lorry_no": "MH-14-GH-1234",
                "source_format": "EDI_856",
                "legacy_etl_status": "QUARANTINED",
                "anomaly_type": "UNMAPPED_SUPPLIER_SKU",
                "ingested_at": pd.Timestamp.now(),
            }
        ]
    )

    marts = client.compute_analytical_marts()
    lineage = marts["asn_lineage_mart"]
    matched = lineage[lineage["asn_line_id"] == "ASN-XREF-TEST-01"]
    assert len(matched) == 1
    assert matched["resolved_part_num"].iloc[0] == "ENG-INJ-PZO-22"
    assert matched["sku_match_method"].iloc[0] == "VENDOR_CATALOG_ALIAS"
    assert matched["sku_confidence"].iloc[0] >= 0.90
    client.close()


def test_telemetry_and_query_profiler(tmp_path) -> None:
    client = TonoplastClient(data_dir=str(tmp_path))
    marts = client.compute_analytical_marts()
    telemetry = marts["telemetry"]

    assert telemetry["engine_mode"] == "DUCKDB_EMBEDDED"
    assert telemetry["compute_source"] == "DUCKDB_VIEWS"
    assert telemetry["latency_ms"] > 0
    assert telemetry["total_rows_evaluated"] >= 500
    assert telemetry["udf_engine"] == "DUCKDB_IN_PROCESS_UDFS"
    assert len(telemetry["latency_stages_ms"]) == 7
    assert "view_ap_three_way_reconciliation" in telemetry["latency_stages_ms"]
    client.close()


def test_what_if_scenario_simulation_additive_waterfall(tmp_path) -> None:
    client = TonoplastClient(data_dir=str(tmp_path))
    null_sim = client.compute_simulation_marts(0, 0.0, 1.0)
    assert null_sim["delta_net_exposure"] == 0.0
    assert null_sim["delta_total_exposure"] == 0.0
    assert null_sim["delta_min_hours_to_halt"] == 0.0

    shock_sim = client.compute_simulation_marts(3, 0.20, 1.25)
    base_net = shock_sim["baseline"]["financial_roi_mart"]["net_exposure"]
    sim_net = shock_sim["simulated"]["financial_roi_mart"]["net_exposure"]
    assert sim_net > base_net
    assert shock_sim["delta_net_exposure"] > 0

    wf = shock_sim["waterfall_data"]
    assert len(wf) == 5
    assert wf[0]["Amount"] == base_net
    assert wf[4]["Amount"] == sim_net
    assert sum(step["Amount"] for step in wf[:4]) == pytest.approx(wf[4]["Amount"], abs=0.01)
    client.close()


def test_duckdb_simulation_parameters_are_session_isolated(tmp_path) -> None:
    db_file = str(tmp_path / "shared.duckdb")
    a = TonoplastClient(data_dir=str(tmp_path), db_path=db_file)
    a.bootstrap_schema_and_data()
    b = TonoplastClient(data_dir=str(tmp_path), db_path=db_file)
    b.connect()
    b._schema_bootstrapped = True

    base_b = b.compute_analytical_marts()["financial_roi_mart"]["net_exposure"]
    shock_a = a.compute_analytical_marts(3, 0.2, 1.2)["financial_roi_mart"]["net_exposure"]
    assert shock_a != pytest.approx(base_b)

    # Connection B's session variable isolates its view read from Connection A's scenario
    b.conn.execute(f"SET VARIABLE tonoplast_session_id = '{b.session_id}'")
    rows = b._fetch_df(f"SELECT SUM(revenue_at_risk_net) AS n FROM {b.schema}.vw_bom_line_starvation_risk")
    assert float(rows.iloc[0]["n"]) == pytest.approx(base_b, abs=0.01)
    a.close()
    b.close()


def test_scale_benchmark_suite() -> None:
    from tonoplast.benchmarks.scale_benchmark import (
        get_verified_scale_benchmark,
        run_million_row_stress_benchmark,
        run_scale_benchmark,
    )

    bench = get_verified_scale_benchmark(network_hop_penalty_ms=0.0)
    assert bench["max_scale_rows"] == 10000
    assert len(bench["results_table"]) == 4

    live_res = run_scale_benchmark(scales=[500], network_hop_penalty_ms=0.0)
    assert len(live_res["results_table"]) == 1
    assert live_res["results_table"][0]["columnar_latency_ms"] > 0.0

    m_res = run_million_row_stress_benchmark()
    assert m_res["is_live_database"] is True
    assert len(m_res["results"]) == 3


def test_broken_connection_raises_explicit_errors(tmp_path) -> None:
    class BrokenConn:
        def execute(self, *args, **kwargs):
            raise RuntimeError("Simulated database failure")

        def create_function(self, *args, **kwargs):
            raise RuntimeError("Simulated UDF registration failure")

    client = TonoplastClient(data_dir=str(tmp_path))
    client.conn = BrokenConn()  # type: ignore[assignment]
    with pytest.raises(DatabaseBootstrapError):
        client.bootstrap_schema_and_data()

    client.conn = BrokenConn()  # type: ignore[assignment]
    client._schema_bootstrapped = True
    client.ensure_data_loaded()
    for name, df in client.tables.items():
        client._table_snapshots[name] = id(df)
    with pytest.raises(DatabaseWriteError):
        client.approve_harmonization_override(
            asn_line_id="ASN-L-9011",
            resolved_part_num="AXL-HUB-DUC-14",
            normalized_qty=600.0,
            normalized_uom="EA",
            normalized_eta_date="2026-10-12",
        )


def test_plugin_registry_auth_and_notification_hooks(tmp_path) -> None:
    events = []

    class CustomAuth:
        def current_tenant(self) -> TenantContext:
            return TenantContext(tenant_id="acme", plant_id="PLT-2", user_id="sec_user", roles=("viewer",))

        def can_approve_override(self, tenant: TenantContext) -> bool:
            return "approver" in tenant.roles

    class CaptureSink:
        def notify_shortage(self, payload, tenant: TenantContext) -> None:
            events.append((payload, tenant.tenant_id))

    registry = PluginRegistry(auth_provider=CustomAuth(), notification_sinks=[CaptureSink()])
    client = TonoplastClient(data_dir=str(tmp_path), plugin_registry=registry)
    client.bootstrap_schema_and_data()

    # Viewer lacks override permission
    with pytest.raises(DatabaseWriteError):
        client.approve_harmonization_override("ASN-L-9011", "AXL-HUB-DUC-14", 600.0, "EA", "2026-10-12")

    # Grant approver role and verify notification sink fires
    class ApproverAuth(CustomAuth):
        def current_tenant(self) -> TenantContext:
            return TenantContext(tenant_id="acme", plant_id="PLT-2", user_id="lead_1", roles=("approver",))

    registry.set_auth_provider(ApproverAuth())
    client.approve_harmonization_override("ASN-L-9011", "AXL-HUB-DUC-14", 600.0, "EA", "2026-10-12")
    assert len(events) == 1
    assert events[0][1] == "acme"
    assert events[0][0]["asn_line_id"] == "ASN-L-9011"
    client.close()


def test_catalog_and_schema_same_name_qualification(tmp_path) -> None:
    """Verifies DuckDB file stem matching schema name (e.g., tonoplast.duckdb) works cleanly."""
    db_file = str(tmp_path / "tonoplast.duckdb")
    client = TonoplastClient(data_dir=str(tmp_path), db_path=db_file)
    mode, _ = client.bootstrap_schema_and_data()
    assert mode == "DUCKDB_EMBEDDED"
    assert client.sql_schema == "tonoplast"
    marts = client.compute_analytical_marts()
    assert marts["financial_roi_mart"]["net_exposure"] == pytest.approx(52_905_000.0, abs=0.01)
    client.close()


def test_bundled_uom_and_reason_code_taxonomy_cover_marts(tmp_path) -> None:
    """Verifies bundled YAML UOM synonyms and mismatch reason-code taxonomies cover live DuckDB verdicts."""
    assert UOM_SYNONYM_MAP["NO"] == "EA"
    assert normalize_uom_quantity(5, "PCS", "EA") == 5.0

    client = TonoplastClient(data_dir=str(tmp_path))
    marts = client.compute_analytical_marts()
    for verdict in set(marts["triage_queue"]["operational_verdict"].dropna().astype(str)):
        assert verdict in REASON_CODE_TAXONOMY
    for ap_verdict in set(marts["ap_reconciliation_mart"]["ap_verdict"].dropna().astype(str)):
        assert ap_verdict in REASON_CODE_TAXONOMY
    client.close()
