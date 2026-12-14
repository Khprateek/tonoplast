"""Tests for built-in webhook sinks, shortage alerts, API rate limiting, and PII scrubbing (issue #13)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from tonoplast.api.server import create_app
from tonoplast.engine import TonoplastClient
from tonoplast.engine.plugins import PluginRegistry, WebhookNotificationSink
from tonoplast.ingestion import scrub_pii_columns, validate_and_prepare_table


@pytest.fixture()
def webhook_server():
    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append(json.loads(body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/hook", received
    srv.shutdown()


class _BrokenSink:
    def notify_shortage(self, payload, tenant):
        raise RuntimeError("sink down")


def test_env_webhook_sinks_receive_override_and_shortage_alerts(tmp_path, monkeypatch, webhook_server) -> None:
    url, received = webhook_server
    monkeypatch.setenv("TONOPLAST_WEBHOOK_URL", url)
    monkeypatch.setenv("TONOPLAST_SLACK_WEBHOOK_URL", url + "?slack=1")

    client = TonoplastClient(data_dir=str(tmp_path), db_path=":memory:", demo_mode=True)
    try:
        client.bootstrap_schema_and_data()
        assert len(client.plugins.notification_sinks) == 2
        client.plugins.register_notification_sink(_BrokenSink())  # must not break delivery or the caller

        asn_id = str(client.tables["ASN_LINES_RAW"].iloc[0]["asn_line_id"])
        client.approve_harmonization_override(asn_id, "PART-X", 5.0, "EA", "2026-11-01")
        json_msg, slack_msg = received[0], received[1]
        assert json_msg["event"] == "OVERRIDE_APPROVED" and json_msg["asn_line_id"] == asn_id
        assert json_msg["tenant_id"] == "default"
        assert set(slack_msg) == {"text"} and "OVERRIDE_APPROVED" in slack_msg["text"]

        received.clear()
        alerts = client.dispatch_shortage_alerts()
        assert alerts, "demo plant has components starving inside the horizon"
        assert all(a["event"] == "CRITICAL_SHORTAGE" and a["hours_to_starvation"] < 48 for a in alerts)
        assert all(a["true_net_deficit_qty"] > 0 and "currency_code" in a for a in alerts)
        assert len(received) == 2 * len(alerts)

        # Already-alerted shortages are not re-sent while they persist.
        assert client.dispatch_shortage_alerts() == []
    finally:
        client.close()


def test_webhook_sink_rejects_non_http_urls() -> None:
    with pytest.raises(ValueError):
        WebhookNotificationSink("file:///etc/passwd")
    assert PluginRegistry().register_env_notification_sinks() == 0


def test_shortage_alert_endpoint(tmp_path) -> None:
    api = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=True, shared=False)
    with TestClient(api) as client:
        r = client.post("/api/v1/alerts/shortages")
        assert r.status_code == 200
        assert r.json()["alerts_sent"] > 0
        assert client.post("/api/v1/alerts/shortages").json()["alerts_sent"] == 0
        assert client.post("/api/v1/alerts/shortages", params={"horizon_hours": 0}).status_code == 422


def test_api_rate_limit_per_ip(tmp_path) -> None:
    api = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False, rate_limit_per_min=2)
    with TestClient(api) as client:
        assert client.get("/api/v1/summary").status_code == 200
        assert client.get("/api/v1/summary").status_code == 200
        blocked = client.get("/api/v1/summary")
        assert blocked.status_code == 429
        assert 1 <= int(blocked.headers["Retry-After"]) <= 60
        assert client.get("/health").status_code == 200
        assert client.get("/health").json()["rate_limit_per_min"] == 2

    off = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False, rate_limit_per_min=0)
    with TestClient(off) as client:
        assert all(client.get("/api/v1/summary").status_code == 200 for _ in range(5))


def test_rate_limit_runs_before_api_key_check(tmp_path) -> None:
    api = create_app(
        data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False, api_key="s3cret", rate_limit_per_min=1
    )
    with TestClient(api) as client:
        assert client.get("/api/v1/summary", headers={"X-API-Key": "guess-1"}).status_code == 401
        assert client.get("/api/v1/summary", headers={"X-API-Key": "guess-2"}).status_code == 429


def test_pii_scrubbing_before_csv_and_duckdb_persistence(tmp_path, monkeypatch) -> None:
    df = pd.DataFrame({"vehicle_lorry_no": ["MH-12-AB-1234", "", None], "qty": [1, 2, 3]})
    once = scrub_pii_columns(df, ["vehicle_lorry_no", "missing_col"], "salt-a")
    token = once.iloc[0]["vehicle_lorry_no"]
    assert token.startswith("PII-") and len(token) == 20 and "1234" not in token
    assert once.iloc[1]["vehicle_lorry_no"] == "" and pd.isna(once.iloc[2]["vehicle_lorry_no"])
    assert scrub_pii_columns(once, ["vehicle_lorry_no"], "salt-a").equals(once)  # idempotent
    assert scrub_pii_columns(df, ["vehicle_lorry_no"], "salt-b").iloc[0]["vehicle_lorry_no"] != token
    with pytest.raises(ValueError):
        scrub_pii_columns(df, ["vehicle_lorry_no"], "")

    monkeypatch.setenv("TONOPLAST_PII_COLUMNS", "vehicle_lorry_no, carrier_name")
    monkeypatch.setenv("TONOPLAST_PII_SALT", "salt-a")
    rep = validate_and_prepare_table(
        pd.DataFrame(
            [{"PO Number": "PO-1", "SKU": "S-1", "Qty": 4, "UOM": "EA", "Lorry No": "MH-12-AB-1234", "Carrier": "Demo Roadways"}]
        ),
        "ASN_LINES_RAW",
    )
    client = TonoplastClient(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False)
    try:
        client.bootstrap_schema_and_data()
        client.ingest_table("ASN_LINES_RAW", rep.dataframe, persist_csv=True)
        db_row = client.conn.execute("SELECT vehicle_lorry_no, carrier_name, po_number_ref FROM tonoplast.ASN_LINES_RAW").fetchone()
        assert db_row[0] == token and db_row[1].startswith("PII-") and db_row[2] == "PO-1"
        csv_text = (tmp_path / "asn_lines_raw.csv").read_text()
        assert "MH-12-AB-1234" not in csv_text and "Demo Roadways" not in csv_text
    finally:
        client.close()
