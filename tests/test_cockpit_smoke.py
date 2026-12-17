"""End-to-End Cockpit SPA Serving, Desktop Workspace & FastAPI Integration Smoke Tests."""

from __future__ import annotations

import re
import threading
from fastapi.testclient import TestClient

from tonoplast.api.server import create_app
from tonoplast.engine import reset_shared_clients
from tonoplast.engine.client import _DUCKDB_LOCK
from tonoplast.engine.paths import resolve_asset_path, resolve_web_dist_dir
from tonoplast.ingestion import TEMPLATE_TABLE_ORDER


def test_spa_dist_and_static_assets_served(tmp_path) -> None:
    """Verifies compiled React SPA bundle exists and FastAPI serves HTML, JS, CSS, and logos."""
    web_dist = resolve_web_dist_dir()
    assert web_dist is not None and (web_dist / "index.html").is_file()

    app = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=True, shared=False)
    with TestClient(app) as client:
        root_res = client.get("/")
        assert root_res.status_code == 200
        html = root_res.text
        assert "Tonoplast" in html

        assets = re.findall(r'(?:src|href)="(/(?:assets|images)/[^"]+)"', html)
        assert len(assets) >= 2
        for asset_url in assets:
            asset_res = client.get(asset_url)
            assert asset_res.status_code == 200, f"Static asset missing: {asset_url}"

        assert client.get("/images/logo.png").status_code == 200
        assert client.get("/images/logo_white.png").status_code == 200
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/nonexistent-endpoint").status_code == 404


def test_workspace_config_schemas_and_readonly_sql(tmp_path, monkeypatch) -> None:
    """Verifies workspace metadata, schema catalog, and strict read-only DuckDB SQL queries."""
    monkeypatch.setenv("TONOPLAST_CURRENCY_CODE", "USD")
    monkeypatch.delenv("TONOPLAST_CURRENCY_SYMBOL", raising=False)
    monkeypatch.setenv("TONOPLAST_FACILITY_NAME", "Detroit Plant-2")

    app = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=True, shared=False)
    with TestClient(app) as client:
        cfg = client.get("/api/v1/workspace/config").json()
        assert cfg["facility_name"] == "Detroit Plant-2"
        assert cfg["currency_code"] == "USD"
        assert cfg["currency_symbol"] == "$"
        assert cfg["demo_mode"] is True

        schemas = client.get("/api/v1/schemas").json()
        assert len(schemas["tables"]) == len(TEMPLATE_TABLE_ORDER)
        assert any("vw_ap_three_way_reconciliation" in v for v in schemas["views"])

        sql_ok = client.post(
            "/api/v1/sql/query",
            json={"query": f"SELECT COUNT(*) AS cnt FROM {cfg['schema']}.vw_ap_three_way_reconciliation"},
        )
        assert sql_ok.status_code == 200
        assert sql_ok.json()["rows"][0]["cnt"] == 11

        sql_blocked = client.post(
            "/api/v1/sql/query",
            json={"query": "DROP TABLE tonoplast.SUPPLIER_INVOICES"},
        )
        assert sql_blocked.status_code == 400


def test_empty_workspace_api_and_desktop_switch(tmp_path, monkeypatch) -> None:
    """Verifies clean empty workspace startup and isolated desktop workspace switching."""
    home = tmp_path / "desktop_home"
    monkeypatch.setenv("TONOPLAST_HOME", str(home))
    monkeypatch.setenv("TONOPLAST_DESKTOP_MODE", "true")
    monkeypatch.setenv("TONOPLAST_DEMO_MODE", "false")
    reset_shared_clients()
    try:
        app = create_app(data_dir=str(tmp_path / "init_raw"), db_path=":memory:", demo_mode=False, shared=True)
        with TestClient(app) as client:
            summary = client.get("/api/v1/summary").json()
            assert summary["exposure_summary"]["net_exposure"] == 0.0
            assert summary["ap_summary"]["disputed_cash_amount"] == 0.0

            cfg = client.get("/api/v1/workspace/config").json()
            assert cfg["desktop_mode"] is True

            sw = client.post("/api/v1/workspace/switch", json={"workspace": "Chakan Plant 2", "create": True})
            assert sw.status_code == 200
            assert sw.json()["slug"] == "chakan-plant-2"

            cfg_after = client.get("/api/v1/workspace/config").json()
            assert cfg_after["active_workspace_slug"] == "chakan-plant-2"
            assert cfg_after["facility_name"] == "Chakan Plant 2"
    finally:
        reset_shared_clients()


def test_desktop_workspace_persistence_and_launcher(tmp_path) -> None:
    """Verifies persistent desktop workspaces, frozen path helpers, and unified launcher command."""
    from tonoplast.cli import build_parser
    from tonoplast.desktop.launcher import build_desktop_parser, build_server_command, find_free_port
    from tonoplast.desktop.workspaces import (
        create_workspace,
        get_active_workspace_slug,
        list_workspaces,
        resolve_workspace_paths,
        sanitize_workspace_slug,
        set_active_workspace_slug,
    )

    assert sanitize_workspace_slug("Chakan Plant #1") == "chakan-plant-1"
    assert sanitize_workspace_slug("../escape") == "escape"
    assert sanitize_workspace_slug("") == "default"

    home = tmp_path / "tonoplast_home"
    ws_default = resolve_workspace_paths(base_dir=home, create=True)
    assert ws_default.slug == "default"
    assert ws_default.raw_dir.is_dir()
    assert ws_default.db_path.name == "tonoplast_db.duckdb"

    ws_plant = create_workspace("Pune Stamping Unit", base_dir=home)
    assert ws_plant.slug == "pune-stamping-unit"
    assert ws_plant.display_name == "Pune Stamping Unit"
    set_active_workspace_slug(ws_plant.slug, base_dir=home)
    assert get_active_workspace_slug(base_dir=home) == "pune-stamping-unit"

    listed = {ws.slug for ws in list_workspaces(base_dir=home)}
    assert {"default", "pune-stamping-unit"}.issubset(listed)

    assert resolve_asset_path("logo.png").exists()
    port = find_free_port("127.0.0.1")
    assert 1024 <= port <= 65535

    cmd = build_server_command(
        data_dir=ws_plant.raw_dir,
        db_path=ws_plant.db_path,
        host="127.0.0.1",
        api_port=8123,
        demo_mode=False,
    )
    assert cmd[:4] == [cmd[0], "-m", "tonoplast.cli", "serve"]
    assert "--api-port" in cmd and "8123" in cmd
    assert "--demo" not in cmd

    cli_args = build_parser().parse_args(["desktop", "--workspace", "Pune", "--browser", "--no-api"])
    assert cli_args.command == "desktop"
    assert cli_args.workspace == "Pune"
    assert cli_args.browser is True
    assert cli_args.no_api is True

    desktop_args = build_desktop_parser().parse_args(["--workspace", "Chakan", "--demo"])
    assert desktop_args.workspace == "Chakan"
    assert desktop_args.demo is True


def test_desktop_netfx_config_and_browser_fallback(tmp_path, monkeypatch) -> None:
    """Verifies MOTW .NET config generation and browser fallback if pywebview fails."""
    import sys
    import types
    import webbrowser
    from tonoplast.desktop import launcher

    cfg_path = launcher._write_netfx_remote_config(tmp_path)
    assert cfg_path.exists()
    assert '<loadFromRemoteSources enabled="true"/>' in cfg_path.read_text(encoding="utf-8")

    class _FakeProc:
        def poll(self):
            return 0

        returncode = 0

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    fake_webview = types.ModuleType("webview")
    fake_webview.create_window = lambda *a, **kw: None
    fake_webview.start = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("mock clr failure"))

    opened_urls: list[str] = []
    monkeypatch.setenv("TONOPLAST_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(launcher, "find_free_port", lambda host="127.0.0.1": 8999)
    monkeypatch.setattr(launcher, "wait_for_http_ready", lambda *a, **kw: True)
    monkeypatch.setattr(launcher, "_configure_win_netfx", lambda *a, **kw: None)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **kw: _FakeProc())
    monkeypatch.setattr(webbrowser, "open", lambda url: opened_urls.append(url) or True)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    rc = launcher.launch_desktop(workspace="Test Plant", browser_only=False)
    assert rc == 0
    assert opened_urls == ["http://127.0.0.1:8999"]


def test_readonly_sql_blocks_external_access_and_literal_keywords(tmp_path) -> None:
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("build-system SECRET_MARKER", encoding="utf-8")
    csv_file = tmp_path / "secret.csv"
    csv_file.write_text("secret_marker\nSECRET_CSV_MARKER\n", encoding="utf-8")

    app = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(app) as client:
        external = client.post(
            "/api/v1/sql/query",
            json={"query": f"SELECT * FROM read_text('{secret_file.as_posix()}')"},
        )
        assert external.status_code == 400
        assert "file system operations are disabled" in external.json()["detail"].lower()
        assert "SECRET_MARKER" not in external.text

        external_csv = client.post(
            "/api/v1/sql/query",
            json={"query": f"SELECT * FROM read_csv('{csv_file.as_posix()}')"},
        )
        assert external_csv.status_code == 400
        assert "file system operations are disabled" in external_csv.json()["detail"].lower()
        assert "SECRET_CSV_MARKER" not in external_csv.text

        literal = client.post(
            "/api/v1/sql/query",
            json={"query": "SELECT 'DELETE FROM x' AS note"},
        )
        assert literal.status_code == 200
        assert literal.json()["rows"][0]["note"] == "DELETE FROM x"

        line_comment = client.post(
            "/api/v1/sql/query",
            json={"query": "SELECT 1 AS ok -- UPDATE now\n"},
        )
        assert line_comment.status_code == 200
        assert line_comment.json()["rows"][0]["ok"] == 1

        block_comment = client.post(
            "/api/v1/sql/query",
            json={"query": "/* DROP TABLE x */ SELECT 1 AS ok"},
        )
        assert block_comment.status_code == 200
        assert block_comment.json()["rows"][0]["ok"] == 1

        real_write = client.post(
            "/api/v1/sql/query",
            json={"query": "SELECT 1; DROP TABLE t"},
        )
        assert real_write.status_code == 400
        assert "read-only" in real_write.json()["detail"].lower()

        normal = client.post(
            "/api/v1/sql/query",
            json={"query": "SELECT 1 AS ok"},
        )
        assert normal.status_code == 200
        assert normal.json()["rows"][0]["ok"] == 1


def test_readonly_query_serializes_under_duckdb_lock(tmp_path) -> None:
    app = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(app) as client:
        engine = app.state.client
        engine.execute_readonly_query("SELECT 1 AS ok")
        result: dict[str, object] = {}
        started = threading.Event()
        done = threading.Event()
        blocked_wait_seconds = 0.4

        def worker() -> None:
            started.set()
            try:
                df = engine.execute_readonly_query("SELECT 1 AS ok")
                result["rows"] = [
                    {key: (value.item() if hasattr(value, "item") else value) for key, value in row.items()}
                    for row in df.to_dict("records")
                ]
            except Exception as exc:
                result["error"] = str(exc)
            finally:
                done.set()

        with _DUCKDB_LOCK:
            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            assert started.wait(timeout=2)
            assert not done.wait(timeout=blocked_wait_seconds)
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert "error" not in result
        assert result.get("rows") == [{"ok": 1}]


def test_readonly_sql_rejects_lexer_bypass_payloads(tmp_path) -> None:
    app = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(app) as client:
        bypasses = [
            "SELECT 'unclosed",
            "SELECT $$'$$ ; DROP TABLE t",
            "SELECT 1; -- UPDATE\rDROP TABLE x",
            "SELECT E'\\'' ; DROP TABLE x",
            "/* /* */ DROP TABLE t */ SELECT 1",
            "EXPLAIN ANALYZE DELETE FROM t",
            "SELECT 1; DELETE FROM t",
        ]
        for payload in bypasses:
            response = client.post("/api/v1/sql/query", json={"query": payload})
            assert response.status_code == 400, payload
            assert "read-only" in response.json()["detail"].lower(), payload

        lowercase = client.post("/api/v1/sql/query", json={"query": "select 1 AS ok"})
        assert lowercase.status_code == 200
        assert lowercase.json()["rows"][0]["ok"] == 1

        word_boundary = client.post("/api/v1/sql/query", json={"query": "SELECT 1 AS updated_at"})
        assert word_boundary.status_code == 200
        assert word_boundary.json()["columns"] == ["updated_at"]


def test_readonly_query_connection_rejects_write_under_read_only_tx(tmp_path) -> None:
    app = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(app) as client:
        engine = app.state.client
        engine.execute_readonly_query("SELECT 1 AS ok")
        rejected = False
        try:
            engine.execute_readonly_query("CREATE TABLE ro_probe(id INT)")
        except Exception:
            rejected = True
        assert rejected
        assert engine.execute_readonly_query("SELECT 1 AS ok").to_dict("records")[0]["ok"] == 1
