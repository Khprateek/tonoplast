"""Self-updating GitHub Releases checker and SHA-256 verified installer launcher."""

from __future__ import annotations

import hashlib
from importlib.metadata import PackageNotFoundError, version as pkg_version
import json
import os
from pathlib import Path
import platform
import re
import ssl
import subprocess
import sys
from typing import Any, Dict, Tuple
from urllib.parse import urlparse
import urllib.request

from tonoplast.desktop.workspaces import get_desktop_home
from tonoplast.engine.domain_config import parse_bool_env

DEFAULT_RELEASE_API = "https://api.github.com/repos/tonoplast-labs/tonoplast/releases/latest"
ALLOWED_DOWNLOAD_HOSTS = {
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def get_current_version() -> str:
    """Return installed tonoplast package version."""
    try:
        return pkg_version("tonoplast")
    except PackageNotFoundError:
        return "0.3.7"


def parse_semver(value: str) -> Tuple[int, int, int]:
    """Parse major.minor.patch tuple from tag or version string."""
    match = _SEMVER_RE.search((value or "").strip())
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def preferred_asset_candidates(system_name: str | None = None) -> list[str]:
    """Return ordered desktop installer/archive asset names for the current OS."""
    os_name = (system_name or platform.system()).strip().lower()
    if os_name == "windows":
        return [
            "tonoplast-desktop-windows-x64-setup.exe",
            "tonoplast-desktop-windows-x64.zip",
        ]
    if os_name == "darwin":
        return [
            "tonoplast-desktop-macos.dmg",
            "tonoplast-desktop-macos.tar.gz",
        ]
    return []


def parse_sha256sums(content: str) -> Dict[str, str]:
    """Parse standard sha256sum file lines into filename -> lowercase hex digest."""
    checksums: Dict[str, str] = {}
    for line in (content or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        parts = raw.split(maxsplit=1)
        if len(parts) != 2:
            continue
        digest, fname = parts[0].strip().lower(), parts[1].strip().lstrip("*")
        if len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest):
            checksums[Path(fname).name] = digest
    return checksums


def _is_allowed_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and host in ALLOWED_DOWNLOAD_HOSTS


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _http_get_bytes(url: str, *, timeout_s: float = 15.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"TonoplastDesktop/{get_current_version()}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, context=_ssl_context(), timeout=timeout_s) as resp:  # noqa: S310
        return resp.read()


def check_for_desktop_update(
    *,
    release_api_url: str | None = None,
    system_name: str | None = None,
    timeout_s: float = 5.0,
) -> Dict[str, Any]:
    """Check GitHub Releases for a newer desktop installer; returns offline status if disconnected."""
    current = get_current_version()
    if parse_bool_env(os.getenv("TONOPLAST_OFFLINE"), default=False):
        return {
            "status": "offline",
            "current_version": current,
            "latest_version": current,
            "update_available": False,
            "message": "Offline mode enabled (TONOPLAST_OFFLINE=true).",
        }

    api_url = (release_api_url or os.getenv("TONOPLAST_UPDATE_URL") or DEFAULT_RELEASE_API).strip()
    try:
        payload = json.loads(_http_get_bytes(api_url, timeout_s=timeout_s).decode("utf-8"))
    except Exception as exc:
        return {
            "status": "offline",
            "current_version": current,
            "latest_version": current,
            "update_available": False,
            "message": f"Update check skipped ({exc}).",
        }

    tag_name = str(payload.get("tag_name") or "").strip()
    latest = tag_name.lstrip("v") or current
    update_available = parse_semver(latest) > parse_semver(current)

    assets = payload.get("assets") or []
    by_name = {str(a.get("name") or ""): str(a.get("browser_download_url") or "") for a in assets if isinstance(a, dict)}

    chosen_name = None
    chosen_url = None
    for candidate in preferred_asset_candidates(system_name):
        if by_name.get(candidate):
            chosen_name = candidate
            chosen_url = by_name[candidate]
            break

    checksums_url = by_name.get("SHA256SUMS.txt") or None
    return {
        "status": "ok",
        "current_version": current,
        "latest_version": latest,
        "update_available": bool(update_available and chosen_url),
        "asset_name": chosen_name,
        "download_url": chosen_url,
        "checksums_url": checksums_url,
        "release_url": str(payload.get("html_url") or "https://github.com/tonoplast-labs/tonoplast/releases"),
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def download_and_launch_update(
    *,
    release_api_url: str | None = None,
    base_dir: Path | None = None,
    system_name: str | None = None,
    launch_installer: bool = True,
    allow_untrusted_urls: bool = False,
) -> Dict[str, Any]:
    """Download the latest installer, verify SHA-256 when published, and launch upgrade."""
    info = check_for_desktop_update(release_api_url=release_api_url, system_name=system_name, timeout_s=10.0)
    if info.get("status") != "ok":
        raise RuntimeError(info.get("message") or "Cannot reach release server while offline.")
    if not info.get("update_available") or not info.get("download_url") or not info.get("asset_name"):
        return {
            "status": "up_to_date",
            "current_version": info["current_version"],
            "latest_version": info["latest_version"],
            "sha256_verified": False,
        }

    download_url = str(info["download_url"])
    asset_name = Path(str(info["asset_name"])).name
    checksums_url = info.get("checksums_url")

    if not allow_untrusted_urls and not _is_allowed_url(download_url):
        raise ValueError(f"Blocked untrusted download host for '{download_url}'.")

    updates_dir = get_desktop_home(base_dir) / "updates"
    updates_dir.mkdir(parents=True, exist_ok=True)
    target_path = updates_dir / asset_name

    # Download installer bytes
    target_path.write_bytes(_http_get_bytes(download_url, timeout_s=120.0))

    sha256_verified = False
    if checksums_url:
        if not allow_untrusted_urls and not _is_allowed_url(str(checksums_url)):
            target_path.unlink(missing_ok=True)
            raise ValueError(f"Blocked untrusted checksum host for '{checksums_url}'.")
        sums = parse_sha256sums(_http_get_bytes(str(checksums_url), timeout_s=15.0).decode("utf-8"))
        expected = sums.get(asset_name)
        if not expected:
            target_path.unlink(missing_ok=True)
            raise ValueError(f"SHA256SUMS.txt does not contain checksum for '{asset_name}'.")
        actual = _sha256_file(target_path)
        if actual != expected:
            target_path.unlink(missing_ok=True)
            raise ValueError(f"SHA-256 mismatch for '{asset_name}': expected {expected}, got {actual}.")
        sha256_verified = True

    if launch_installer:
        lower = asset_name.lower()
        if sys.platform == "win32" and lower.endswith(".exe"):
            subprocess.Popen(  # noqa: S603
                [str(target_path), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
                close_fds=True,
            )
        elif sys.platform == "darwin" and lower.endswith(".dmg"):
            subprocess.Popen(["open", str(target_path)], close_fds=True)  # noqa: S603
        elif sys.platform == "win32":
            subprocess.Popen(["explorer.exe", f"/select,{target_path}"], close_fds=True)  # noqa: S603

    return {
        "status": "launching",
        "current_version": info["current_version"],
        "latest_version": info["latest_version"],
        "asset_name": asset_name,
        "asset_path": str(target_path),
        "sha256_verified": sha256_verified,
    }
