"""Runtime asset resolution safe across source checkouts, wheels, and frozen bundles."""

from __future__ import annotations

from pathlib import Path
import sys


def resolve_project_root() -> Path:
    """Resolve the writable/source project root or PyInstaller bundle directory."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[3]


def resolve_asset_path(*parts: str) -> Path:
    """Locate an asset file across frozen bundles, installed package data, or repo root."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / Path(*parts))
        candidates.append(Path(meipass) / Path(*parts))

    pkg_root = Path(__file__).resolve().parents[1]
    candidates.append(pkg_root / "assets" / Path(*parts))

    repo_root = Path(__file__).resolve().parents[3]
    candidates.append(repo_root / "assets" / Path(*parts))

    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[-1]


def resolve_web_dist_dir() -> Path | None:
    """Locate the compiled SPA frontend directory (`web_dist`) if present."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "tonoplast" / "web_dist")
        candidates.append(Path(meipass) / "web_dist")

    pkg_root = Path(__file__).resolve().parents[1]
    candidates.append(pkg_root / "web_dist")

    repo_root = Path(__file__).resolve().parents[3]
    candidates.append(repo_root / "src" / "tonoplast" / "web_dist")

    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return None


def resolve_rules_dir() -> Path:
    """Locate the bundled YAML rule-pack directory across source, wheels, and PyInstaller bundles."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "tonoplast" / "rules")
        candidates.append(Path(meipass) / "rules")

    pkg_root = Path(__file__).resolve().parents[1]
    candidates.append(pkg_root / "rules")

    repo_root = Path(__file__).resolve().parents[3]
    candidates.append(repo_root / "src" / "tonoplast" / "rules")

    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[-1]
