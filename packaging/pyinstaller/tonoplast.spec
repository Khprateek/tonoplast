# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Tonoplast Desktop (Windows & macOS)."""

from pathlib import Path
import sys
import tomllib
from PyInstaller.utils.hooks import collect_all, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parents[1]

try:
    APP_VERSION = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
except Exception:
    APP_VERSION = "0.3.7"

datas = [
    (str(REPO_ROOT / "src" / "tonoplast" / "engine" / "*.sql"), "tonoplast/engine"),
    (str(REPO_ROOT / "src" / "tonoplast" / "rules" / "*.yml"), "tonoplast/rules"),
    (str(REPO_ROOT / "src" / "tonoplast" / "web_dist"), "tonoplast/web_dist"),
    (str(REPO_ROOT / "assets" / "logo.png"), "assets"),
    (str(REPO_ROOT / "assets" / "logo_white.png"), "assets"),
]
binaries = []
hiddenimports = [
    "tonoplast.api.server",
    "tonoplast.cli",
    "tonoplast.desktop.launcher",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
]

for pkg in ("duckdb", "openpyxl", "webview", "clr_loader", "pythonnet", "certifi"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas.extend(pkg_datas)
        binaries.extend(pkg_bins)
        hiddenimports.extend(pkg_hidden)
    except Exception:
        pass

hiddenimports.extend(collect_submodules("tonoplast"))

icon_file = None
logo_png = REPO_ROOT / "assets" / "logo.png"
if sys.platform == "win32" and logo_png.exists():
    try:
        from PIL import Image

        ico_target = REPO_ROOT / "build" / "tonoplast.ico"
        ico_target.parent.mkdir(parents=True, exist_ok=True)
        Image.open(logo_png).save(
            ico_target,
            format="ICO",
            sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)],
        )
        icon_file = str(ico_target)
    except Exception:
        icon_file = None
elif sys.platform == "darwin" and logo_png.exists():
    try:
        from PIL import Image

        icns_target = REPO_ROOT / "build" / "tonoplast.icns"
        icns_target.parent.mkdir(parents=True, exist_ok=True)
        Image.open(logo_png).save(icns_target, format="ICNS")
        icon_file = str(icns_target)
    except Exception:
        icon_file = None

a = Analysis(
    [str(SPEC_DIR / "tonoplast_entry.py")],
    pathex=[str(REPO_ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "mkdocs", "twine", "streamlit", "plotly", "matplotlib", "pyarrow"],
    noarchive=False,
)
pyz = PYZ(a.pure)

gui_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Tonoplast",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=icon_file,
)

cli_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tonoplast-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    icon=icon_file,
)

coll = COLLECT(
    gui_exe,
    cli_exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="Tonoplast",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Tonoplast.app",
        icon=icon_file,
        bundle_identifier="io.tonoplast.desktop",
        info_plist={
            "CFBundleShortVersionString": APP_VERSION,
            "NSHighResolutionCapable": True,
        },
    )
