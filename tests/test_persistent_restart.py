from tonoplast.engine.client import TonoplastClient


def _client(tmp_path):
    return TonoplastClient(
        data_dir=str(tmp_path / "raw"),
        db_path=str(tmp_path / "ws" / "test.duckdb"),
        demo_mode=False,
    )


def test_audit_chain_valid_after_restart_with_leading_zero_part(tmp_path):
    c1 = _client(tmp_path)
    c1.bootstrap_schema_and_data()
    c1.approve_harmonization_override(
        asn_line_id="ASN-L1",
        resolved_part_num="00123",
        normalized_qty=5.0,
        normalized_uom="EA",
        normalized_eta_date="2026-12-31",
    )
    c1.close()

    c2 = _client(tmp_path)
    c2.bootstrap_schema_and_data()
    ledger, chain_valid = c2.get_verified_audit_ledger()
    assert chain_valid is True
    assert ledger.iloc[0]["resolved_part_num"] == "00123"
    c2.close()



def test_restart_with_omitted_asn_dates_and_leading_zero_ids(tmp_path):
    import pandas as pd

    c1 = _client(tmp_path)
    c1.ingest_table(
        "ASN_LINES_RAW",
        pd.DataFrame(
            {
                "asn_line_id": ["ASN-L1"],
                "asn_number": ["ASN-001"],
                "supplier_id": ["SUP-1"],
                "po_number_ref": ["006204"],
                "po_line_number_ref": [1],
                "raw_supplier_sku": ["008801"],
                "raw_shipped_qty": [10],
                "raw_shipped_uom": ["EA"],
                "raw_shipment_date": [""],
                "raw_eta_date": [""],
                "carrier_name": ["CARRIER"],
                "vehicle_lorry_no": ["TRK-1"],
                "source_format": ["CSV"],
                "legacy_etl_status": ["OK"],
                "anomaly_type": ["NONE"],
                "ingested_at": ["2026-12-16 10:00:00"],
            }
        ),
    )
    c1.close()

    c2 = _client(tmp_path)
    c2.bootstrap_schema_and_data()  # currently raises DatabaseBootstrapError
    row = c2.tables["ASN_LINES_RAW"].iloc[0]
    assert row["raw_shipment_date"] == ""
    assert row["raw_eta_date"] == ""
    assert row["po_number_ref"] == "006204"
    assert row["raw_supplier_sku"] == "008801"
    c2.close()