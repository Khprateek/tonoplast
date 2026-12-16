"""Desktop window launcher and frozen PyInstaller entrypoint for Tonoplast."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from typing import Sequence
import urllib.error
import urllib.request
import webbrowser

from tonoplast.desktop.workspaces import (
    get_desktop_home,
    resolve_workspace_paths,
    set_active_workspace_slug,
)

_NETFX_REMOTE_CONFIG = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    "<configuration>\n"
    "  <runtime>\n"
    '    <loadFromRemoteSources enabled="true"/>\n'
    "  </runtime>\n"
    "</configuration>\n"
)


def _write_netfx_remote_config(base_dir: Path | None = None) -> Path:
    """Write a .NET Framework AppDomain config permitting local extracted DLLs."""
    cfg_dir = get_desktop_home(base_dir)
    cfg_path = cfg_dir / "netfx_remote.config"
    if not cfg_path.exists() or cfg_path.read_text(encoding="utf-8") != _NETFX_REMOTE_CONFIG:
        cfg_path.write_text(_NETFX_REMOTE_CONFIG, encoding="utf-8")
    return cfg_path


def _configure_win_netfx(base_dir: Path | None = None) -> None:
    """Pre-load pythonnet with loadFromRemoteSources enabled for downloaded Windows bundles."""
    if sys.platform != "win32":
        return
    try:
        import clr_loader
        import pythonnet

        cfg_path = _write_netfx_remote_config(base_dir)
        runtime = clr_loader.get_netfx(config_file=cfg_path)
        pythonnet.load(runtime)
    except Exception:
        # Leave default runtime discovery / browser fallback to handle non-desktop envs.
        return


def find_free_port(host: str = "127.0.0.1") -> int:
    """Reserve and return an available localhost TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def wait_for_http_ready(
    url: str,
    *,
    timeout_s: float = 30.0,
    poll_interval_s: float = 0.25,
    proc: subprocess.Popen[bytes] | subprocess.Popen[str] | None = None,
) -> bool:
    """Poll a local health endpoint directly (bypassing proxies) until HTTP 200 or timeout."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            with opener.open(url, timeout=2.0) as resp:
                if 200 <= int(resp.status) < 400:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(poll_interval_s)
    return False


def build_server_command(
    *,
    data_dir: Path,
    db_path: Path,
    host: str,
    api_port: int,
    ui_port: int | None = None,
    demo_mode: bool = False,
    enable_api: bool = True,
) -> list[str]:
    """Construct the child FastAPI + SPA server command for source Python or frozen binaries."""
    del ui_port, enable_api
    serve_args = [
        "serve",
        "--data-dir",
        str(data_dir),
        "--db-path",
        str(db_path),
        "--host",
        host,
        "--api-port",
        str(api_port),
    ]
    if demo_mode:
        serve_args.append("--demo")

    if getattr(sys, "frozen", False):
        return [sys.executable, "--desktop-server", *serve_args]
    return [sys.executable, "-m", "tonoplast.cli", *serve_args]


class _DesktopWindowApi:
    """JS-to-Python window control bridge exposed to the unified custom titlebar."""

    def __init__(self) -> None:
        self._window: object | None = None
        self._maximized: bool = False

    def attach(self, window: object | None) -> None:
        self._window = window
        if window is None:
            return
        events = getattr(window, "events", None)
        if events is not None:
            try:
                events.maximized += self._on_maximized
                events.restored += self._on_restored
            except Exception:
                pass

    def _on_maximized(self) -> None:
        self._maximized = True

    def _on_restored(self) -> None:
        self._maximized = False

    def is_maximized(self) -> bool:
        return self._maximized

    def minimize(self) -> None:
        if self._window is not None and hasattr(self._window, "minimize"):
            self._window.minimize()

    def toggle_maximize(self) -> bool:
        if self._window is None:
            return self._maximized
        if self._maximized and hasattr(self._window, "restore"):
            self._window.restore()
            self._maximized = False
        elif hasattr(self._window, "maximize"):
            self._window.maximize()
            self._maximized = True
        return self._maximized

    def close(self) -> None:
        if self._window is not None and hasattr(self._window, "destroy"):
            self._window.destroy()

    def resize_window(self, width: int, height: int) -> None:
        if self._window is not None and hasattr(self._window, "resize"):
            self._window.resize(max(1024, int(width)), max(680, int(height)))


def _terminate_process(proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=6.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3.0)


def launch_desktop(
    *,
    workspace: str | None = None,
    demo_mode: bool = False,
    browser_only: bool = False,
    enable_api: bool = True,
    host: str = "127.0.0.1",
    api_port: int | None = None,
    ui_port: int | None = None,
) -> int:
    """Start local DuckDB + unified FastAPI SPA in persistent desktop storage and open window."""
    del enable_api
    ws = resolve_workspace_paths(workspace, create=True)
    set_active_workspace_slug(ws.slug)

    requested_port = api_port if api_port is not None else ui_port
    resolved_port = requested_port if requested_port is not None else find_free_port(host)

    env = os.environ.copy()
    env["TONOPLAST_DESKTOP_MODE"] = "true"
    env["TONOPLAST_DEMO_MODE"] = "true" if demo_mode else "false"
    env["TONOPLAST_FACILITY_NAME"] = ws.display_name
    env["DATA_OUTPUT_DIR"] = str(ws.raw_dir)
    env["TONOPLAST_DB_PATH"] = str(ws.db_path)

    cmd = build_server_command(
        data_dir=ws.raw_dir,
        db_path=ws.db_path,
        host=host,
        api_port=resolved_port,
        demo_mode=demo_mode,
    )

    server_log_path = get_desktop_home() / "server.log"
    log_stream = None
    try:
        log_stream = open(server_log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        log_stream = None

    popen_kwargs: dict[str, object] = {"env": env}
    if log_stream is not None:
        popen_kwargs["stdout"] = log_stream
        popen_kwargs["stderr"] = subprocess.STDOUT
    if sys.platform == "win32" and not browser_only:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    proc = subprocess.Popen(cmd, **popen_kwargs)  # noqa: S603
    app_url = f"http://{host}:{resolved_port}"
    health_url = f"{app_url}/health"

    try:
        if not wait_for_http_ready(health_url, timeout_s=30.0, proc=proc):
            exit_code = proc.poll()
            if exit_code is not None:
                print(
                    f"[Tonoplast Desktop] Local server exited early (code={exit_code}) before serving {health_url}",
                    file=sys.stderr,
                )
            else:
                print(f"[Tonoplast Desktop] Timed out waiting for local server at {health_url}", file=sys.stderr)
            if log_stream is not None:
                log_stream.flush()
            try:
                if server_log_path.is_file():
                    tail = server_log_path.read_text(encoding="utf-8", errors="replace").strip()
                    if tail:
                        print(
                            f"[Tonoplast Desktop] Server log ({server_log_path}):\n{tail[-2000:]}",
                            file=sys.stderr,
                        )
            except OSError:
                pass
            return 1

        use_webview = False
        webview_mod = None
        if not browser_only:
            _configure_win_netfx()
            try:
                import webview as _webview

                webview_mod = _webview
                use_webview = True
            except ImportError:
                use_webview = False

        if use_webview and webview_mod is not None:
            try:
                settings_map = getattr(webview_mod, "settings", None)
                if isinstance(settings_map, dict):
                    settings_map["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
                window_api = _DesktopWindowApi()
                window = webview_mod.create_window(
                    f"Tonoplast — {ws.display_name}",
                    app_url,
                    js_api=window_api,
                    width=1380,
                    height=880,
                    min_size=(1024, 680),
                    frameless=True,
                    easy_drag=False,
                    background_color="#0E231C",
                )
                window_api.attach(window)
                webview_mod.start()
                return 0
            except Exception as exc:
                print(
                    f"[Tonoplast Desktop] Native window unavailable ({exc}); opening default browser at {app_url}",
                    file=sys.stderr,
                )

        print(f"[Tonoplast Desktop] Ready at {app_url} (workspace='{ws.slug}', db='{ws.db_path}')")
        webbrowser.open(app_url)
        while proc.poll() is None:
            time.sleep(0.5)
        return int(proc.returncode or 0)
    except KeyboardInterrupt:
        return 0
    finally:
        _terminate_process(proc)
        if log_stream is not None:
            try:
                log_stream.close()
            except OSError:
                pass


def build_desktop_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tonoplast-desktop",
        description="Launch Tonoplast as a local-first desktop application.",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="Persistent plant workspace name or slug (defaults to last active workspace).",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Start with synthetic plant sample data instead of an empty workspace.",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Open in default OS web browser instead of native webview window.",
    )
    parser.add_argument("--no-api", action="store_true", help="Compatibility flag (no-op).")
    parser.add_argument("--api-port", type=int, default=None, help="Bind specific server port.")
    parser.add_argument("--ui-port", type=int, default=None, help="Alias for --api-port.")
    return parser


def _ensure_stdio_for_frozen_gui() -> None:
    """Guarantee non-None stdout/stderr when running as a Windows windowed executable."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        from tonoplast.desktop.workspaces import get_desktop_home

        log_path = get_desktop_home() / "desktop.log"
        stream = open(log_path, "a", encoding="utf-8")
    except Exception:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = stream  # type: ignore[assignment]


def main(argv: Sequence[str] | None = None) -> int:
    """Entrypoint supporting frozen desktop worker dispatch (`--desktop-server`) and GUI boot."""
    _ensure_stdio_for_frozen_gui()
    raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    if raw_argv and raw_argv[0] == "--desktop-server":
        from tonoplast.cli import main as cli_main

        return cli_main(raw_argv[1:])

    args = build_desktop_parser().parse_args(raw_argv)
    return launch_desktop(
        workspace=args.workspace,
        demo_mode=args.demo,
        browser_only=args.browser,
        enable_api=not args.no_api,
        api_port=args.api_port,
        ui_port=args.ui_port,
    )


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    raise SystemExit(main())
