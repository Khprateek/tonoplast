"""Offline-safe unit and API tests for the desktop self-updater."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from fastapi.testclient import TestClient

from tonoplast.api.server import create_app
from tonoplast.desktop import updater
from tonoplast.engine import reset_shared_clients


def test_semver_and_checksum_parsing() -> None:
    assert updater.parse_semver("v0.3.4") == (0, 3, 4)
    assert updater.parse_semver("0.3.10") > updater.parse_semver("0.3.4")
    assert updater.preferred_asset_candidates("Windows")[0] == "tonoplast-desktop-windows-x64-setup.exe"
    assert updater.preferred_asset_candidates("Darwin")[0] == "tonoplast-desktop-macos.dmg"

    sums = updater.parse_sha256sums(
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa  tonoplast-desktop-windows-x64-setup.exe\n"
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb *tonoplast-desktop-macos.dmg\n"
    )
    assert sums["tonoplast-desktop-windows-x64-setup.exe"] == "a" * 64
    assert sums["tonoplast-desktop-macos.dmg"] == "b" * 64


def test_update_check_respects_offline_mode_and_network_errors(monkeypatch) -> None:
    monkeypatch.setenv("TONOPLAST_OFFLINE", "true")
    res = updater.check_for_desktop_update()
    assert res["status"] == "offline"
    assert res["update_available"] is False

    monkeypatch.delenv("TONOPLAST_OFFLINE", raising=False)
    monkeypatch.setattr(updater, "_http_get_bytes", lambda *a, **kw: (_ for _ in ()).throw(OSError("no internet")))
    res_err = updater.check_for_desktop_update()
    assert res_err["status"] == "offline"
    assert res_err["update_available"] is False


def test_download_verifies_sha256_and_rejects_mismatch(tmp_path: Path, monkeypatch) -> None:
    payload_bytes = b"MZ-fake-setup-installer-bytes"
    good_hash = hashlib.sha256(payload_bytes).hexdigest()
    release_json = json.dumps(
        {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/tonoplast-labs/tonoplast/releases/tag/v9.9.9",
            "assets": [
                {
                    "name": "tonoplast-desktop-windows-x64-setup.exe",
                    "browser_download_url": "https://github.com/tonoplast-labs/tonoplast/releases/download/v9.9.9/tonoplast-desktop-windows-x64-setup.exe",
                },
                {
                    "name": "SHA256SUMS.txt",
                    "browser_download_url": "https://github.com/tonoplast-labs/tonoplast/releases/download/v9.9.9/SHA256SUMS.txt",
                },
            ],
        }
    ).encode("utf-8")

    def fake_get_good(url: str, *, timeout_s: float = 15.0) -> bytes:
        del timeout_s
        if url.endswith("latest"):
            return release_json
        if url.endswith("SHA256SUMS.txt"):
            return f"{good_hash}  tonoplast-desktop-windows-x64-setup.exe\n".encode("utf-8")
        return payload_bytes

    monkeypatch.setattr(updater, "_http_get_bytes", fake_get_good)
    ok = updater.download_and_launch_update(base_dir=tmp_path, system_name="Windows", launch_installer=False)
    assert ok["status"] == "launching"
    assert ok["sha256_verified"] is True
    assert Path(ok["asset_path"]).read_bytes() == payload_bytes

    def fake_get_tampered(url: str, *, timeout_s: float = 15.0) -> bytes:
        del timeout_s
        if url.endswith("latest"):
            return release_json
        if url.endswith("SHA256SUMS.txt"):
            return f"{'0' * 64}  tonoplast-desktop-windows-x64-setup.exe\n".encode("utf-8")
        return payload_bytes

    monkeypatch.setattr(updater, "_http_get_bytes", fake_get_tampered)
    try:
        updater.download_and_launch_update(base_dir=tmp_path, system_name="Windows", launch_installer=False)
        raise AssertionError("Expected ValueError on SHA-256 mismatch")
    except ValueError as exc:
        assert "SHA-256 mismatch" in str(exc)
    assert not Path(ok["asset_path"]).exists()


def test_desktop_update_api_endpoints(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TONOPLAST_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TONOPLAST_DESKTOP_MODE", "true")
    monkeypatch.setenv("TONOPLAST_OFFLINE", "true")
    reset_shared_clients()
    try:
        app = create_app(data_dir=str(tmp_path / "raw"), db_path=":memory:", demo_mode=False, shared=True)
        with TestClient(app) as client:
            cfg = client.get("/api/v1/workspace/config").json()
            assert cfg["app_version"]
            chk = client.get("/api/v1/desktop/update-check")
            assert chk.status_code == 200
            assert chk.json()["status"] == "offline"

            monkeypatch.setenv("TONOPLAST_DESKTOP_MODE", "false")
            blocked = client.post("/api/v1/desktop/update-apply")
            assert blocked.status_code == 400
    finally:
        reset_shared_clients()
