"""Unit tests for the entry point (launcher.py).

These cover the real decision + contract logic without opening a window:
- env → mode dispatch (web shell by default, smoke when CI asks),
- the WebView2-runtime loud-fail (a blank-window failure mode),
- the single-worker / daemon-thread / factory uvicorn contract,
- health-gated startup and the correct loopback window URL.

The actual native window is validated by a manual Windows smoke, not here.
"""

from __future__ import annotations

import asyncio
import socket
import struct
import sys
import threading
import time

import httpx
import pytest

import launcher


# --- env parsing -----------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, False),
        ("", False),
        ("0", False),
        ("false", False),
        ("FALSE", False),
        ("no", False),
        ("off", False),
        ("1", True),
        ("true", True),
        ("yes", True),
        ("  1  ", True),
    ],
)
def test_env_flag_truthy(raw, expected):
    assert launcher._env_flag_truthy(raw) is expected


def test_web_smoke_enabled_reads_env():
    assert launcher._web_smoke_enabled({"PHOTO_MANAGER_WEB_SMOKE": "1"}) is True
    assert launcher._web_smoke_enabled({"PHOTO_MANAGER_WEB_SMOKE": "0"}) is False
    assert launcher._web_smoke_enabled({}) is False


def test_web_port_default_and_override():
    assert launcher._web_port({}) == launcher._DEFAULT_WEB_PORT
    assert launcher._web_port({"PHOTO_MANAGER_WEB_PORT": "9123"}) == 9123
    # A non-integer override must fall back to the default, not crash launch.
    assert launcher._web_port({"PHOTO_MANAGER_WEB_PORT": "nope"}) == launcher._DEFAULT_WEB_PORT


# --- WebView2 runtime gate -------------------------------------------------


def test_ensure_webview2_ok_when_present(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    launcher._ensure_webview2(version_query=lambda: "120.0.2210.61")  # no raise


def test_ensure_webview2_raises_when_missing(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(RuntimeError, match="WebView2 Runtime is required"):
        launcher._ensure_webview2(version_query=lambda: None)


def test_ensure_webview2_noop_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")

    def _boom():
        raise AssertionError("version_query must not run on non-Windows")

    launcher._ensure_webview2(version_query=_boom)  # no raise, query untouched


def test_query_webview2_version_none_off_windows(monkeypatch):
    # Contract: the WebView2 registry probe does not apply off Windows.
    monkeypatch.setattr(sys, "platform", "linux")
    assert launcher._query_webview2_version() is None


@pytest.mark.skipif(sys.platform != "win32", reason="winreg is Windows-only")
def test_query_webview2_version_reads_pv(monkeypatch):
    import winreg

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(winreg, "OpenKey", lambda *a, **k: _Key())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda *a: ("120.0.2210.61", winreg.REG_SZ))
    assert launcher._query_webview2_version() == "120.0.2210.61"


@pytest.mark.skipif(sys.platform != "win32", reason="winreg is Windows-only")
def test_query_webview2_version_none_when_absent(monkeypatch):
    import winreg

    def _missing(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(winreg, "OpenKey", _missing)
    assert launcher._query_webview2_version() is None


@pytest.mark.skipif(sys.platform != "win32", reason="winreg is Windows-only")
def test_query_webview2_version_rejects_placeholder(monkeypatch):
    import winreg

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    # EdgeUpdate leaves a "0.0.0.0" pv behind when the runtime is not really
    # installed — that must read as absent, not present.
    monkeypatch.setattr(winreg, "OpenKey", lambda *a, **k: _Key())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda *a: ("0.0.0.0", winreg.REG_SZ))
    assert launcher._query_webview2_version() is None


# --- uvicorn boot contract -------------------------------------------------


def test_serve_uvicorn_is_single_worker_daemon_factory(monkeypatch):
    captured = {}

    class _FakeThread:
        def __init__(self, target, name=None, daemon=None):
            captured["thread"] = {"target": target, "name": name, "daemon": daemon}
            self.started = False

        def start(self):
            self.started = True

    monkeypatch.setattr(threading, "Thread", _FakeThread)

    server, thread = launcher._serve_uvicorn(8765)

    config = server.config
    assert config.app == "app.web.main:create_app"
    assert config.factory is True
    assert config.host == "127.0.0.1"
    assert config.port == 8765
    assert config.workers == 1  # single-worker: execute-lock is per-process
    assert config.reload is False
    assert captured["thread"]["target"] == server.run
    assert captured["thread"]["daemon"] is True
    assert thread.started is True


# --- health gate -----------------------------------------------------------


def test_wait_for_health_returns_true_on_200(monkeypatch):
    class _Resp:
        status_code = 200

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp())
    assert launcher._wait_for_health(8765, timeout=1.0) is True


def test_wait_for_health_times_out(monkeypatch):
    def _refused(*a, **k):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "get", _refused)
    assert launcher._wait_for_health(8765, timeout=0.05, interval=0.01) is False


# --- run_web orchestration -------------------------------------------------


class _RecordingServer:
    def __init__(self):
        self.should_exit = False


class _RecordingThread:
    def __init__(self):
        self.joined = False

    def join(self, timeout=None):
        self.joined = True


def test_run_web_opens_window_at_loopback_and_shuts_down(monkeypatch):
    import webview

    server, thread = _RecordingServer(), _RecordingThread()
    windows = []

    monkeypatch.setattr(launcher, "_ensure_webview2", lambda: None)
    monkeypatch.setattr(launcher, "_serve_uvicorn", lambda port: (server, thread))
    monkeypatch.setattr(launcher, "_wait_for_health", lambda port: True)
    monkeypatch.setattr(webview, "create_window", lambda *a, **k: windows.append((a, k)))
    monkeypatch.setattr(webview, "start", lambda *a, **k: None)

    assert launcher.run_web(port=8765) == 0
    (title, url), kwargs = windows[0]
    assert title == "Photo Manager"
    assert url == "http://127.0.0.1:8765"  # loopback only, never 0.0.0.0
    assert server.should_exit is True  # graceful uvicorn shutdown on window close
    assert thread.joined is True


def test_run_web_raises_when_server_never_healthy(monkeypatch):
    import webview

    opened = []
    monkeypatch.setattr(launcher, "_ensure_webview2", lambda: None)
    monkeypatch.setattr(
        launcher, "_serve_uvicorn", lambda port: (_RecordingServer(), _RecordingThread())
    )
    monkeypatch.setattr(launcher, "_wait_for_health", lambda port: False)
    monkeypatch.setattr(webview, "create_window", lambda *a, **k: opened.append(a))

    with pytest.raises(RuntimeError, match="did not become healthy"):
        launcher.run_web(port=8765)
    assert opened == []  # never open a window over a dead server


# --- top-level dispatch ----------------------------------------------------


def test_main_opens_the_web_shell_with_no_env_set(monkeypatch):
    # #646: the web shell is the only client, so a bare launch must open it —
    # no opt-in env var. This is the regression that would ship a build the
    # user double-clicks and nothing happens.
    monkeypatch.delenv("PHOTO_MANAGER_WEB", raising=False)
    monkeypatch.delenv("PHOTO_MANAGER_WEB_SMOKE", raising=False)
    monkeypatch.setattr(launcher, "run_web", lambda: 7)
    assert launcher.main() == 7


def test_main_ignores_a_leftover_photo_manager_web_value(monkeypatch):
    # The var used to select the client; an installer or a user shell profile
    # may still set it (including to a falsey value). It must not turn the
    # only remaining client off, and it must not raise.
    monkeypatch.delenv("PHOTO_MANAGER_WEB_SMOKE", raising=False)
    monkeypatch.setattr(launcher, "run_web", lambda: 7)
    for value in ("1", "0", "false", ""):
        monkeypatch.setenv("PHOTO_MANAGER_WEB", value)
        assert launcher.main() == 7


# --- web smoke (packaging CI, #772) ----------------------------------------


def test_run_web_smoke_healthy_returns_zero_and_shuts_down(monkeypatch):
    server, thread = _RecordingServer(), _RecordingThread()
    server.started = True  # uvicorn sets this after a successful bind+startup
    monkeypatch.setattr(launcher, "_serve_uvicorn", lambda port: (server, thread))
    monkeypatch.setattr(launcher, "_wait_for_health", lambda port: True)

    assert launcher.run_web_smoke(port=8765) == 0
    assert server.should_exit is True  # graceful shutdown, not process teardown
    assert thread.joined is True


def test_run_web_smoke_rejects_foreign_server_on_port(monkeypatch):
    # Regression (found live): our uvicorn failed to bind because ANOTHER
    # photo-manager instance owned the port, its /api/health answered 200,
    # and the smoke false-passed. Health 200 alone is not proof that OUR
    # server started — Server.started must also be true.
    server, thread = _RecordingServer(), _RecordingThread()
    server.started = False  # bind failed; uvicorn never started
    monkeypatch.setattr(launcher, "_serve_uvicorn", lambda port: (server, thread))
    monkeypatch.setattr(launcher, "_wait_for_health", lambda port: True)

    assert launcher.run_web_smoke(port=8765) == 1


def test_run_web_smoke_unhealthy_returns_one_but_still_shuts_down(monkeypatch):
    server, thread = _RecordingServer(), _RecordingThread()
    monkeypatch.setattr(launcher, "_serve_uvicorn", lambda port: (server, thread))
    monkeypatch.setattr(launcher, "_wait_for_health", lambda port: False)

    assert launcher.run_web_smoke(port=8765) == 1
    assert server.should_exit is True
    assert thread.joined is True


def test_main_dispatches_to_smoke_before_the_window(monkeypatch):
    # Smoke wins even when PHOTO_MANAGER_WEB is also set: release.yml runs the
    # frozen exe on a runner with no display, so it must never open a window.
    monkeypatch.setenv("PHOTO_MANAGER_WEB_SMOKE", "1")
    monkeypatch.setenv("PHOTO_MANAGER_WEB", "1")
    monkeypatch.setattr(launcher, "run_web_smoke", lambda: 0)
    monkeypatch.setattr(
        launcher, "run_web", lambda *a, **k: pytest.fail("window path taken in smoke")
    )
    assert launcher.main() == 0


def test_main_surfaces_fatal_and_reraises_on_web_runtime_error(monkeypatch):
    # console=False in the frozen exe means a raised RuntimeError is
    # invisible — main() must route it through _surface_fatal, then
    # still exit non-zero via the re-raise.
    monkeypatch.delenv("PHOTO_MANAGER_WEB_SMOKE", raising=False)
    surfaced = []

    def _boom():
        raise RuntimeError("WebView2 runtime missing")

    monkeypatch.setattr(launcher, "run_web", _boom)
    monkeypatch.setattr(launcher, "_surface_fatal", surfaced.append)

    with pytest.raises(RuntimeError, match="WebView2 runtime missing"):
        launcher.main()
    assert surfaced == ["WebView2 runtime missing"]


def test_surface_fatal_is_noop_when_not_frozen(monkeypatch):
    # Dev runs keep the plain traceback; the MessageBox fires only for the
    # frozen Windows exe (sys.frozen is absent in a normal interpreter).
    monkeypatch.setattr(sys, "platform", "win32")
    assert not getattr(sys, "frozen", False)
    launcher._surface_fatal("boom")  # must not raise, must not block


def test_the_window_keeps_the_layout_for_the_next_start(tmp_path, monkeypatch):
    """pywebview's default private mode drops column widths and panel sizes on close."""
    import types

    started = {}
    fake = types.SimpleNamespace(
        create_window=lambda *a, **k: None, start=lambda *a, **k: started.update(k)
    )
    server = types.SimpleNamespace(should_exit=False)
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher, "_ensure_webview2", lambda: None)
    monkeypatch.setattr(launcher, "_wait_for_health", lambda port: True)
    monkeypatch.setattr(
        launcher, "_serve_uvicorn",
        lambda port: (server, types.SimpleNamespace(join=lambda timeout: None)),
    )

    assert launcher.run_web() == 0
    assert started == {"private_mode": False, "storage_path": str(tmp_path / "webview")}


def test_it_starts_by_a_double_click(monkeypatch):
    """Catches: the packed app has no output then, and every start ends in an error window of uvicorn."""
    import uvicorn

    monkeypatch.setenv("PHOTO_MANAGER_WEB_SMOKE", "1")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    with pytest.raises(ValueError):
        uvicorn.Config("app.web.main:create_app")  # what it is about

    def start() -> int:
        uvicorn.Config("app.web.main:create_app")
        print("nobody sees this")
        return 0

    monkeypatch.setattr(launcher, "run_web_smoke", start)
    assert launcher.main() == 0
    sys.stdout.close()
    sys.stderr.close()


def test_a_helper_process_of_a_scan_does_not_open_the_app_again(monkeypatch):
    """Catches: in the packed app each helper of a scan of 24 files or more is a whole second app."""
    def helped():
        raise SystemExit(0)  # in a helper it does the work, and ends

    monkeypatch.setattr("multiprocessing.freeze_support", helped)
    monkeypatch.setattr(launcher, "run_web", lambda: pytest.fail("the app was opened"))
    monkeypatch.setattr(launcher, "run_web_smoke", lambda: pytest.fail("the app was opened"))
    with pytest.raises(SystemExit):
        launcher.main()


def test_the_smoke_start_fails_when_no_helper_can_be_started(monkeypatch):
    server, thread = _RecordingServer(), _RecordingThread()
    server.started = True
    monkeypatch.setattr(launcher, "_serve_uvicorn", lambda port: (server, thread))
    monkeypatch.setattr(launcher, "_wait_for_health", lambda port: True)
    monkeypatch.setattr(launcher, "_has_helpers", lambda: False)
    assert launcher.run_web_smoke(port=8765) == 1


# A close that the other side hears as a reset. Windows takes two shorts, the others two ints.
_RESET = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)


class _Served:
    """An app on a real server. ``/`` goes on until the browser is gone, a POST works for three seconds."""

    def __init__(self, monkeypatch) -> None:
        import app.web.main

        self.was_closed, self.is_at_work = False, threading.Event()
        monkeypatch.setattr(app.web.main, "create_app", lambda: self)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.server, self.thread = launcher._serve_uvicorn(self.port)
        assert launcher._wait_for_health(self.port, timeout=15)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            while (await receive())["type"] != "lifespan.shutdown":
                await send({"type": "lifespan.startup.complete"})
            self.was_closed = True
            await send({"type": "lifespan.shutdown.complete"})
            return
        if scope["path"] == "/busy":
            time.sleep(1)  # the whole server: nobody who knocks meanwhile is let in
        if scope["method"] == "POST":
            while (await receive()).get("more_body"):
                pass
            self.is_at_work.set()
            await asyncio.sleep(3)
        await send({"type": "http.response.start", "status": 200, "headers": []})

        async def until_gone() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        gone = asyncio.ensure_future(until_gone())
        while scope["path"] != "/api/health" and not gone.done():
            await send({"type": "http.response.body", "body": b"x" * 65536, "more_body": True})
            await asyncio.sleep(0.001)
        gone.cancel()
        await send({"type": "http.response.body", "body": b"ok"})

    def leave_a_page(self, method: str = "GET", more: str = "") -> socket.socket:
        page = socket.create_connection(("127.0.0.1", self.port))
        page.sendall(f"{method} / HTTP/1.1\r\nHost: 127.0.0.1\r\n{more}\r\n".encode())
        return page

    def close(self, within: float) -> bool:
        self.server.should_exit = True
        self.thread.join(timeout=within)
        return self.was_closed and not self.thread.is_alive()


def test_the_app_closes_in_order_although_a_page_was_left_in_the_middle_of_loading(monkeypatch):
    """Catches: the app never ends, and a running scan is not told to stop."""
    served = _Served(monkeypatch)
    pages = [served.leave_a_page() for _ in range(8)]
    assert all(page.recv(1000) for page in pages)
    assert served.close(within=5.0)  # as long as the packed app waits for it
    for page in pages:
        page.close()


def test_what_changes_files_is_finished_and_answered_before_the_app_closes(monkeypatch):
    """Catches: closing the app breaks off an Execute after two seconds, and tells the page that it failed."""
    served = _Served(monkeypatch)
    page = served.leave_a_page("POST")
    assert served.is_at_work.wait(5)
    # Its answer is never read to the end either.
    assert served.close(within=10.0)
    assert page.recv(1000).startswith(b"HTTP/1.1 200")
    page.close()


def test_pages_that_are_gone_before_they_are_let_in_do_not_shut_the_door_for_the_next(monkeypatch):
    """Catches: on Windows the app runs on, and refuses every page until it is started again."""
    served = _Served(monkeypatch)
    busy = socket.create_connection(("127.0.0.1", served.port))
    busy.sendall(b"GET /busy HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    time.sleep(0.3)
    for _ in range(20):
        page = socket.create_connection(("127.0.0.1", served.port))
        page.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, _RESET)
        page.close()
    busy.close()
    time.sleep(1.5)
    assert launcher._wait_for_health(served.port, timeout=5)
    assert served.close(within=5.0)


def test_an_app_that_is_opened_while_the_old_one_ends_does_not_take_the_old_one_for_its_own(monkeypatch):
    """Catches: its window shows the app that is closing, and is dead as soon as that one ends."""
    served = _Served(monkeypatch)
    page = served.leave_a_page("POST")
    assert served.is_at_work.wait(5)
    served.server.should_exit = True
    time.sleep(1)
    assert served.thread.is_alive()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", served.port), timeout=5)
    assert served.close(within=10.0)
    page.close()


def test_a_page_that_never_sent_the_rest_of_its_request_does_not_keep_the_app_open(monkeypatch):
    served = _Served(monkeypatch)
    page = served.leave_a_page("POST", more="Content-Length: 10\r\n")
    time.sleep(0.5)
    assert served.close(within=5.0)
    page.close()
