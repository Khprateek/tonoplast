# Tonoplast Desktop Packaging & Distribution

This directory holds the packaging definitions used by [`.github/workflows/release-desktop.yml`](../.github/workflows/release-desktop.yml) to build standalone offline desktop installers and portable archives.

## Build Targets

| Platform | Output Artifacts | Builder | Notes |
| :--- | :--- | :--- | :--- |
| **Windows (x64)** | `tonoplast-desktop-windows-x64-setup.exe` | PyInstaller + Inno Setup 6 ([`windows/tonoplast.iss`](windows/tonoplast.iss)) | Per-user install (`{localappdata}\Programs\Tonoplast`, no UAC admin prompt required) with Start Menu & Desktop shortcuts. |
| **Windows (Portable)** | `tonoplast-desktop-windows-x64.zip` | PyInstaller ([`pyinstaller/tonoplast.spec`](pyinstaller/tonoplast.spec)) | Extract and launch `Tonoplast.exe` with zero installation. |
| **macOS** | `tonoplast-desktop-macos.dmg` | PyInstaller (`BUNDLE`) + `hdiutil` | Drag-and-drop `Tonoplast.app` disk image. |
| **macOS (Portable)** | `tonoplast-desktop-macos.tar.gz` | PyInstaller | Portable directory archive. |
| **Verification** | `SHA256SUMS.txt` | `sha256sum` | Published alongside every tagged release (`v*`). |

## Distribution Architecture (Zero Backend Bandwidth Load)

- **Community Releases (`~70 MB`)**: Hosted directly on **GitHub Releases CDN** (`releases/latest/download/...`) so downloads never touch an application server.
- **Future Private Enterprise / Large Model Packs**: Keep any backend VM (e.g., API/licensing) free of static binary traffic by storing large private installers or optional OCR/model packs in object storage with zero/low egress (such as **Cloudflare R2**) and issuing short-lived signed redirects from the API.
