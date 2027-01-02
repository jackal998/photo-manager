"""Entry point for the desktop web shell.

Launch modes
------------
- **Default**: starts the FastAPI app under uvicorn on a loopback port in a
  daemon thread, then opens a native Edge WebView2 window (via pywebview)
  pointed at it. This is the desktop packaging of the localhost web app,
  and since #646 it is the only client.
- **Smoke** (``PHOTO_MANAGER_WEB_SMOKE`` truthy): same server boot, health
  check, then exit — no window. Used by the packaging smoke in
  ``release.yml`` where there is no display.

``PHOTO_MANAGER_WEB`` used to select between the two clients before #646.
It is accepted and ignored so an existing shell profile keeps working.

``pywebview`` (and its Windows ``.NET``/pythonnet subtree) is imported
*lazily* inside the window path, so importing this module carries no
pywebview dependency.
"""

from __future__ import annotations

import importlib
import os
import sys
import time
from typing import Callable, Optional

# Loopback host + default port for the embedded web server. 127.0.0.1
# (never 0.0.0.0) keeps the API unreachable off-box — the app is a
# single-user desktop shell, not a network service.
_WEB_HOST = "127.0.0.1"
_DEFAULT_WEB_PORT = 8765

# Evergreen WebView2 Runtime client GUID (Microsoft-documented). A non-empty
# ``pv`` value under any of the EdgeUpdate\Clients keys means the runtime is
# installed. See the "Detect if a suitable WebView2 Runtime is already
# installed" section of the WebView2 distribution docs.
_WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def _env_flag_truthy(raw: Optional[str]) -> bool:
    """True unless *raw* is None or an explicit falsey string.

    Mirrors the app's other boolean env flags: mere presence opts in, but
    an explicit "0"/"false"/"no"/"off" (case-insensitive) turns it back off.
    """
    if raw is None:
        return False
    return raw.strip().lower() not in ("", "0", "false", "no", "off")


def _web_smoke_enabled(env: Optional[dict] = None) -> bool:
    """True when ``PHOTO_MANAGER_WEB_SMOKE`` selects the CI smoke path."""
    return _env_flag_truthy(
        (env if env is not None else os.environ).get("PHOTO_MANAGER_WEB_SMOKE")
    )


def _web_port(env: Optional[dict] = None) -> int:
    """Loopback port for the embedded server.

    ``PHOTO_MANAGER_WEB_PORT`` overrides the default; a non-integer value
    falls back to the default rather than crashing the launch.
    """
    raw = (env if env is not None else os.environ).get("PHOTO_MANAGER_WEB_PORT")
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return _DEFAULT_WEB_PORT


def _query_webview2_version() -> Optional[str]:
    """Return the installed Evergreen WebView2 Runtime version, or None.

    Reads the Microsoft-documented EdgeUpdate ``pv`` value from the
    per-machine (HKLM, including the WOW6432Node 32-bit view) and per-user
    (HKCU) hives. Windows-only: returns None on other platforms, where the
    web shell uses a non-WebView2 backend so the check does not apply.
    """
    if sys.platform != "win32":
        return None
    import winreg  # Windows-only stdlib; imported lazily so non-win32 imports.

    clients = r"Microsoft\EdgeUpdate\Clients" + "\\" + _WEBVIEW2_CLIENT_GUID
    for hive, path in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node" + "\\" + clients),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE" + "\\" + clients),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE" + "\\" + clients),
    ):
        try:
            with winreg.OpenKey(hive, path) as key:
                version, _ = winreg.QueryValueEx(key, "pv")
        except OSError:
            continue
        if version and version != "0.0.0.0":
            return str(version)
    return None


def _ensure_webview2(
    version_query: Callable[[], Optional[str]] = _query_webview2_version,
) -> None:
    """Fail loudly if the WebView2 runtime is required but missing.

    On Windows the web shell renders through the Edge WebView2 runtime; when
    it is absent the pywebview window comes up blank with no obvious cause.
    We check up front and raise a clear, actionable error rather than leaving
    the user staring at a silent black window. No-op on non-Windows (a
    different backend is used there).
    """
    if sys.platform != "win32":
        return
    if version_query() is None:
        raise RuntimeError(
            "The Microsoft Edge WebView2 Runtime is required for the web "
            "shell but was not found. Install the Evergreen runtime from "
            "https://developer.microsoft.com/microsoft-edge/webview2/ and "
            "relaunch."
        )


def _serve_uvicorn(port: int):
    """Start uvicorn for the web app in a daemon thread; return (server, thread).

    Uses ``uvicorn.Server`` (not ``uvicorn.run``) so the GUI event loop can
    own the main thread — pywebview's window loop must run on the main thread
    on Windows/macOS. A single worker is mandatory: ``app.web.main`` keeps a
    per-process ``asyncio.Lock`` for destructive ops that would not serialise
    across worker processes.
    """
    import threading

    import uvicorn

    config = uvicorn.Config(
        "app.web.main:create_app",
        factory=True,
        host=_WEB_HOST,
        port=port,
        reload=False,
        workers=1,
        log_level="info",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    thread.start()
    return server, thread


def _wait_for_health(port: int, timeout: float = 30.0, interval: float = 0.25) -> bool:
    """Poll ``GET /api/health`` until it answers 200 or the timeout elapses."""
    import httpx

    url = f"http://{_WEB_HOST}:{port}/api/health"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(interval)
    return False


def run_web(port: Optional[int] = None) -> int:
    """Boot the embedded server + a native WebView2 window. Blocks until close."""
    import webview  # lazy: keeps pywebview/.NET off the plain import path.
    from loguru import logger

    from infrastructure.app_data import app_data_root
    from infrastructure.logging import init_logging

    init_logging()
    _ensure_webview2()

    resolved_port = port if port is not None else _web_port()
    server, thread = _serve_uvicorn(resolved_port)
    if not _wait_for_health(resolved_port):
        raise RuntimeError(
            f"Embedded web server did not become healthy on "
            f"{_WEB_HOST}:{resolved_port} within the startup timeout."
        )

    logger.info("Opening WebView2 window at http://{}:{}", _WEB_HOST, resolved_port)
    webview.create_window(
        "Photo Manager",
        f"http://{_WEB_HOST}:{resolved_port}",
        width=1280,
        height=800,
    )
    # In its private mode, the default, pywebview drops the page's local storage
    # on close, and with it the column widths, panel sizes and row density.
    webview.start(private_mode=False, storage_path=str(app_data_root() / "webview"))

    # Window closed → ask uvicorn to shut down gracefully so app.web.main's
    # lifespan finally-block runs (scan-cancel + WIC executor drain) instead
    # of the daemon thread being torn down mid-flight at process exit.
    server.should_exit = True
    thread.join(timeout=5.0)
    return 0


def _has_helpers() -> bool:
    """Another process can be started, as a scan of many files does to compute faster.

    In a packed app that needs ``multiprocessing.freeze_support()``: without it each
    helper is a whole second app, and the scan waits for it for good.
    """
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool

    with ProcessPoolExecutor(max_workers=1) as pool:
        try:
            return pool.submit(os.getpid).result(timeout=30.0) != os.getpid()
        except (BrokenProcessPool, TimeoutError):
            return False


def run_web_smoke(port: Optional[int] = None) -> int:
    """Boot the embedded server, wait for ``/api/health``, shut down. No window.

    Packaging smoke for the frozen bundle (release.yml): proves the FastAPI
    app, its bundled ``frontend/dist``, uvicorn, the packages of the search and
    the helper processes of a scan all survive freezing — without needing a
    display or the WebView2 runtime on the CI runner. The
    exit code is the verdict; the windowed exe has no visible stdout.
    """
    from loguru import logger

    from infrastructure.logging import init_logging
    from infrastructure.quiet_onnxruntime import onnxruntime

    init_logging()
    # Loaded only when somebody searches, so the server would be healthy without them.
    try:
        onnxruntime()
        importlib.import_module("tokenizers")
    except ImportError as error:
        logger.error("web smoke: the search cannot run here: {}", error)
        return 1
    resolved_port = port if port is not None else _web_port()
    server, thread = _serve_uvicorn(resolved_port)
    # BOTH conditions: /api/health answering 200 is not enough on its own —
    # if OUR uvicorn failed to bind (port already taken by another instance),
    # the probe would hit the OTHER process's healthy endpoint and false-pass.
    # uvicorn sets Server.started only after ITS startup (bind included).
    healthy = _wait_for_health(resolved_port) and getattr(server, "started", False)
    has_helpers = healthy and _has_helpers()
    server.should_exit = True
    thread.join(timeout=5.0)
    if not healthy:
        logger.error(
            "web smoke: server never became healthy on {}:{}",
            _WEB_HOST,
            resolved_port,
        )
        return 1
    if not has_helpers:
        logger.error("web smoke: no helper process could be started")
        return 1
    logger.info("web smoke: healthy on {}:{} — OK", _WEB_HOST, resolved_port)
    return 0


def _surface_fatal(message: str) -> None:
    """Show a startup-fatal error where a windowed frozen exe can't print.

    The release bundle is built with ``console=False``, so a raised
    RuntimeError (missing WebView2, unhealthy embedded server, missing
    bundled frontend) would otherwise kill the process with no visible
    trace. Only fires for the frozen Windows exe; dev runs keep the
    ordinary traceback.
    """
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Photo Manager", 0x10)


def _give_output_a_place() -> None:
    """A windowed exe that is opened by a double click has no output at all.

    ``sys.stdout`` and ``sys.stderr`` are None then, and uvicorn asks them what they
    are before it starts. What the app has to say goes to its log file anyway.
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def main() -> int:
    """Open the web shell, or run the headless smoke when CI asks for it."""
    import multiprocessing

    _give_output_a_place()
    multiprocessing.freeze_support()  # a helper process of a scan does its work here and ends
    if _web_smoke_enabled():
        return run_web_smoke()
    try:
        return run_web()
    except RuntimeError as exc:
        _surface_fatal(str(exc))
        raise


if __name__ == "__main__":  # pragma: no cover - script entry
    raise SystemExit(main())
