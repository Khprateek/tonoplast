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
