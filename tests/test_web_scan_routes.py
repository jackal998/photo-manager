"""Integration tests for the scan API routes (no real uvicorn, no browser).

Uses Starlette TestClient (httpx) with run_pipeline monkeypatched to a
no-op that calls bus.finished() after a tiny sleep, so SSE delivery is
exercisable synchronously.

Tests:
1. POST /api/scan valid → 201 {task_id uuid-shaped}
2. GET /api/scan/{id}/events streams until 'finished', event names correct
3. POST cancel → 200 {cancel_requested}, second cancel → 409
4. cancel unknown id → 404
5. POST with sources={} → 400
6. second POST /api/scan while one running → 409
7. Cross-import guard: no Qt file imports app.web
"""

from __future__ import annotations

import re
import time
import threading
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.web.main import create_app
from core.app_service.library_fill import FillLibrary
from infrastructure.read_files import ReadFiles
from infrastructure.two_shots_facts import TwoShotsMemory


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(monkeypatch, tmp_path):
    """Fresh FastAPI TestClient per test (new registry, no state leak).

    #652 — POST /api/scan now reads settings.json via ``load_settings()``
    on every request (not just inside the calibration-persist callbacks), so
    the fixture must point PHOTO_MANAGER_HOME at an isolated ``tmp_path``.
    Without this, tests would read the developer's real local settings.json
    (machine-specific ``scan.*`` keys) and become non-hermetic. ``tmp_path``
    is function-scoped, so a test that also requests ``tmp_path`` directly
    gets the SAME directory and can seed/read settings.json there.
    """
    monkeypatch.setenv("PHOTO_MANAGER_HOME", str(tmp_path))

    # Reset the module-level registry singleton so tasks from one test don't
    # bleed into the next.
    import app.web.registry as reg_module
    import app.web.routes.scan as scan_module

    old_registry = reg_module.registry
    from app.web.registry import ScanRegistry
    new_registry = ScanRegistry()
    reg_module.registry = new_registry
    scan_module.registry = new_registry

    app = create_app()
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c

    reg_module.registry = old_registry
    scan_module.registry = old_registry


def _noop_pipeline_factory(delay: float = 0.01):
    """Return a run_pipeline substitute that calls bus.finished() after ``delay``."""
    def _noop(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
        time.sleep(delay)
        bus.finished("/fake/out.sqlite")
    return _noop


@contextmanager
def _scans_by(pipeline):
    """Scan with ``pipeline`` in place of the real one, until every scan has ended. The scan
    looks it up in a thread of its own: on a busy machine that comes after the answer to the
    POST, and then the real one would run."""
    with patch("app.web.routes.scan.run_pipeline", pipeline):
        yield
        for thread in threading.enumerate():
            if re.fullmatch("scan-[0-9a-f]{8}", thread.name):
                thread.join(10)
                assert not thread.is_alive()


def _valid_scan_body(**overrides) -> dict:
    base = {
        "sources": {"D": "/fake/photos"},
        "output_path": "/fake/out.sqlite",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. POST /api/scan valid → 201 {task_id uuid-shaped}
# ---------------------------------------------------------------------------

class TestPostScan:
    def test_valid_request_returns_201_with_uuid_task_id(self, client):
        with _scans_by(_noop_pipeline_factory()):
            resp = client.post("/api/scan", json=_valid_scan_body())

        assert resp.status_code == 201
        body = resp.json()
        assert "task_id" in body
        # Must be a valid UUID.
        uuid.UUID(body["task_id"])  # raises if not valid

    def test_sources_empty_returns_400(self, client):
        resp = client.post("/api/scan", json=_valid_scan_body(sources={}))
        assert resp.status_code == 400

    def test_the_scan_gets_the_picture_cache_and_the_answers_of_earlier_scans(self, client):
        """Without the first, the review decodes every grouped photo again; without
        the second, each scan compares all open pairs again; without the third, it reads
        every file again; without the fourth, the library learns nothing. Nothing shows an error."""
        received = []
        started = threading.Event()

        def _capture(config, cancel_token, bus, keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            received.append((keep_thumbnail, type(shot_answers), type(known_files), type(keep_facts)))
            bus.finished("/fake/out.sqlite")
            started.set()

        service = SimpleNamespace(thumbnail_keeper=lambda: "keeps")
        client.app.state.image_service = service
        with _scans_by(_capture):
            assert client.post("/api/scan", json=_valid_scan_body()).status_code == 201
            assert started.wait(5)
        assert received == [("keeps", TwoShotsMemory, ReadFiles, FillLibrary)]

    @pytest.mark.parametrize(
        "body, locale",
        [({"locale": "zh_TW"}, "zh_TW"), ({}, "en")],
    )
    def test_the_scan_speaks_the_language_of_the_page(self, client, body, locale):
        """The page says which language it shows (#945): the settings do not know it while
        nobody has chosen one."""
        got = []
        started = threading.Event()

        def _capture(config, cancel_token, bus, keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            got.append(config.locale)
            bus.finished("/fake/out.sqlite")
            started.set()

        with _scans_by(_capture):
            assert client.post("/api/scan", json=_valid_scan_body(**body)).status_code == 201
            assert started.wait(5)
        assert got == [locale]

    def test_second_post_while_running_returns_409(self, client):
        """A second POST while first is still running must be rejected with 409."""
        barrier = threading.Barrier(2, timeout=5)

        def _blocking_pipeline(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            # Wait until the test has sent the second POST, then finish.
            barrier.wait()
            bus.finished("/fake/out.sqlite")

        with _scans_by(_blocking_pipeline):
            resp1 = client.post("/api/scan", json=_valid_scan_body())
            assert resp1.status_code == 201

            # The scan thread is now running (blocking at barrier.wait()).
            # A second scan must be rejected.
            resp2 = client.post("/api/scan", json=_valid_scan_body())
            assert resp2.status_code == 409

            # Let the first scan finish.
            barrier.wait()


# ---------------------------------------------------------------------------
# 2. GET /api/scan/{id}/events streams until 'finished'
# ---------------------------------------------------------------------------

class TestScanEvents:
    def test_sse_stream_delivers_finished_event(self, client):
        with _scans_by(_noop_pipeline_factory(0.05)):
            resp = client.post("/api/scan", json=_valid_scan_body())
            task_id = resp.json()["task_id"]

            # Collect SSE lines until the stream closes.
            event_names: list[str] = []
            with client.stream("GET", f"/api/scan/{task_id}/events") as stream:
                for line in stream.iter_lines():
                    if line.startswith("event:"):
                        event_names.append(line.split(":", 1)[1].strip())
                    if "finished" in event_names or "completed_empty" in event_names:
                        break

        assert "finished" in event_names or "completed_empty" in event_names

    def test_sse_idle_stream_emits_named_ping_keepalive(self, client):
        # #661 — while a stream is idle the keepalive must be a NAMED `ping`
        # event, not an SSE comment. Comments (`: ...`) fire no JS handler, so
        # the client's connection-drop watchdog can't observe them; a named
        # event can. A blocking pipeline holds the scan open with no progress
        # events, and a tiny keepalive timeout makes the ping fire immediately.
        # The pipeline idles ~0.3s before finishing; with the keepalive timeout
        # patched to 0.05s that idle window emits several `ping` events, then the
        # `finished` terminal ends the stream naturally (no mid-stream disconnect,
        # which is what makes this fast and non-flaky).
        seen: list[str] = []
        with _scans_by(_noop_pipeline_factory(0.3)), patch("app.web.routes.scan._KEEPALIVE_TIMEOUT_S", 0.05):
            resp = client.post("/api/scan", json=_valid_scan_body())
            task_id = resp.json()["task_id"]

            with client.stream("GET", f"/api/scan/{task_id}/events") as stream:
                for line in stream.iter_lines():
                    seen.append(line)

        saw_ping = any(
            line.startswith("event:") and line.split(":", 1)[1].strip() == "ping"
            for line in seen
        )
        assert saw_ping, f"expected a named `ping` event; saw lines: {seen[:40]}"

    def test_sse_unknown_task_returns_404(self, client):
        resp = client.get("/api/scan/does-not-exist/events")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 3. POST cancel → 200 {cancel_requested}, second cancel → 409
# ---------------------------------------------------------------------------

class TestCancelScan:
    def test_cancel_running_scan_returns_200(self, client):
        barrier = threading.Barrier(2, timeout=5)

        def _blocking(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            barrier.wait()
            bus.finished("/fake/out.sqlite")

        with _scans_by(_blocking):
            resp = client.post("/api/scan", json=_valid_scan_body())
            task_id = resp.json()["task_id"]

            cancel_resp = client.post(f"/api/scan/{task_id}/cancel")
            assert cancel_resp.status_code == 200
            assert cancel_resp.json() == {"status": "cancel_requested"}

            # Release the pipeline so it can exit.
            barrier.wait()

    def test_cancel_already_terminal_returns_409(self, client):
        with _scans_by(_noop_pipeline_factory(0.0)):
            resp = client.post("/api/scan", json=_valid_scan_body())
            task_id = resp.json()["task_id"]

        # Wait until the pipeline finishes.
        deadline = time.monotonic() + 3.0
        import app.web.registry as reg_module
        while time.monotonic() < deadline:
            task = reg_module.registry.get(task_id)
            if task and task.status != "running":
                break
            time.sleep(0.05)

        cancel_resp = client.post(f"/api/scan/{task_id}/cancel")
        assert cancel_resp.status_code == 409

    def test_cancel_unknown_id_returns_404(self, client):
        resp = client.post("/api/scan/nonexistent-id/cancel")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 4. GET /api/health
# ---------------------------------------------------------------------------

class TestHealth:
    def test_health_returns_ok(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# 8. load_settings path resolution
# ---------------------------------------------------------------------------

class TestLoadSettings:
    def test_load_settings_returns_json_settings_instance(self):
        """load_settings must return a JsonSettings pointed at settings.json."""
        from app.web.routes.scan import load_settings
        from infrastructure.settings import JsonSettings

        settings = load_settings()
        assert isinstance(settings, JsonSettings)

    def test_load_settings_respects_photo_manager_home(self, tmp_path, monkeypatch):
        """PHOTO_MANAGER_HOME env var shifts the config root."""
        from app.web.routes.scan import load_settings

        monkeypatch.setenv("PHOTO_MANAGER_HOME", str(tmp_path))
        # Should not raise even if settings.json doesn't exist at that path.
        settings = load_settings()
        # get() on a missing-file settings returns the default.
        assert settings.get("nonexistent.key", "default_val") == "default_val"


# ---------------------------------------------------------------------------
# 9. completed_empty pipeline path
# ---------------------------------------------------------------------------

class TestCompletedEmpty:
    def test_completed_empty_sets_status_finished(self, client):
        """completed_empty() must set task.status='finished' and terminal_event."""
        def _empty_pipeline(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            bus.completed_empty()

        with _scans_by(_empty_pipeline):
            resp = client.post("/api/scan", json=_valid_scan_body())
        assert resp.status_code == 201
        task_id = resp.json()["task_id"]

        # Wait for terminal status.
        import app.web.registry as reg_module
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            task = reg_module.registry.get(task_id)
            if task and task.status != "running":
                break
            time.sleep(0.02)

        assert task.status == "finished"
        assert task.terminal_event["name"] == "completed_empty"


# ---------------------------------------------------------------------------
# 10. Pipeline exception → bus.failed called (scan thread never hangs)
# ---------------------------------------------------------------------------

class TestPipelineException:
    def test_pipeline_exception_calls_bus_failed(self, client):
        """If run_pipeline raises, the scan thread must call bus.failed()."""
        def _crashing_pipeline(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            raise RuntimeError("disk full")

        with _scans_by(_crashing_pipeline):
            resp = client.post("/api/scan", json=_valid_scan_body())
        task_id = resp.json()["task_id"]

        import app.web.registry as reg_module
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            task = reg_module.registry.get(task_id)
            if task and task.status != "running":
                break
            time.sleep(0.02)

        assert task.status == "failed"
        assert "disk full" in task.terminal_event["payload"]["msg"]


# ---------------------------------------------------------------------------
# 11. SSE Last-Event-ID resume: partial replay from buffer
# ---------------------------------------------------------------------------

class TestSseResume:
    def test_last_event_id_header_replays_only_newer_events(self, client):
        """GET /events with Last-Event-ID=N must only replay events with id > N."""
        # Pre-seed a finished task with known buffer contents.
        from app.web.models import ScanTask
        from app.web.routes.scan import SseScanBus
        from core.app_service.cancel_token import _CancelToken
        import asyncio
        import app.web.registry as reg_module

        task = ScanTask(
            task_id="resume-test",
            status="running",
            cancel_token=_CancelToken(),
        )
        # Manually pump events into the buffer via a real loop.
        loop = asyncio.new_event_loop()
        bus = SseScanBus(task, loop)
        bus.log("first")   # id=1
        bus.log("second")  # id=2
        bus.finished("/out.sqlite")  # id=3, terminal
        loop.close()

        reg_module.registry._tasks["resume-test"] = task

        # Resume from id=1: should only see id=2 (log:second) and id=3 (finished).
        event_names: list[str] = []
        with client.stream(
            "GET",
            "/api/scan/resume-test/events",
            headers={"last-event-id": "1"},
        ) as stream:
            for line in stream.iter_lines():
                if line.startswith("event:"):
                    event_names.append(line.split(":", 1)[1].strip())
                if "finished" in event_names:
                    break

        # "first" (id=1) must NOT appear; "finished" (id=3) must appear.
        assert "log" in event_names  # the second log
        assert "finished" in event_names

    def test_aged_out_last_event_id_returns_terminal_event(self, client):
        """If Last-Event-ID is not in the 500-ring buffer, inject terminal event."""
        from app.web.models import ScanTask
        from app.web.routes.scan import SseScanBus
        from core.app_service.cancel_token import _CancelToken
        import asyncio
        import app.web.registry as reg_module

        task = ScanTask(
            task_id="aged-out-test",
            status="running",
            cancel_token=_CancelToken(),
        )
        loop = asyncio.new_event_loop()
        bus = SseScanBus(task, loop)
        bus.finished("/out.sqlite")  # id=1
        loop.close()

        reg_module.registry._tasks["aged-out-test"] = task

        # Request id=9999 which is NOT in buffer → aged-out path → inject terminal.
        event_names: list[str] = []
        with client.stream(
            "GET",
            "/api/scan/aged-out-test/events",
            headers={"last-event-id": "9999"},
        ) as stream:
            for line in stream.iter_lines():
                if line.startswith("event:"):
                    event_names.append(line.split(":", 1)[1].strip())
                if event_names:
                    break

        assert "finished" in event_names


# ---------------------------------------------------------------------------
# 12. read_knee_measured → store_read_knee called on settings
# ---------------------------------------------------------------------------

class TestBusReadKneeMeasured:
    def test_read_knee_measured_persists_via_settings(self, client):
        """read_knee_measured must emit event AND call store_read_knee."""
        from app.web.models import ScanTask
        from app.web.routes.scan import SseScanBus
        from core.app_service.cancel_token import _CancelToken
        from unittest.mock import MagicMock, patch
        import asyncio

        task = ScanTask(
            task_id="knee-test",
            status="running",
            cancel_token=_CancelToken(),
        )
        loop = asyncio.new_event_loop()
        bus = SseScanBus(task, loop)
        loop.close()

        mock_settings = MagicMock()
        mock_settings.get.return_value = {}

        summary = {"device": r"\\NAS", "knee": 2, "sole_ramping": True}
        with patch("app.web.routes.scan.load_settings", return_value=mock_settings):
            bus.read_knee_measured(summary)

        with task.buffer_lock:
            events = list(task.event_buffer)
        assert any(name == "read_knee_measured" for _, name, _ in events)
        mock_settings.set.assert_called_once()
        mock_settings.save.assert_called_once()


# ---------------------------------------------------------------------------
# 13. #652 — calibration read-back (hash-pool rates / read-knee cache /
#     exif_workers) resolved from settings.json before a scan starts
# ---------------------------------------------------------------------------

class TestCalibrationReadback:
    """POST /api/scan previously hardcoded hash_pool="thread", exif_workers=2,
    and never consulted scan.hash_pool_cache / scan.read_knee_cache — every
    web scan re-measured calibration from scratch even when the Qt desktop
    (reading the SAME settings.json) would have reused a prior measurement.
    """

    def test_cold_scan_resolves_qt_parity_defaults_from_empty_settings(self, client):
        """First scan against an empty settings.json: "auto" pool (Qt's
        default), no cached rates, no cached knees, exif_workers=2 — the
        genuine cache-miss shape, not the old hardcoded "thread"/2/None/{}."""
        captured = {}

        def _capture(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            captured["config"] = config
            bus.finished("/fake/out.sqlite")

        with _scans_by(_capture):
            resp = client.post("/api/scan", json=_valid_scan_body())
        assert resp.status_code == 201

        config = captured["config"]
        assert config.hash_pool == "auto"
        assert config.hash_pool_rates is None
        assert config.autotune_knees == {}
        assert config.exif_workers == 2

    def test_warm_scan_reuses_persisted_calibration(self, client, tmp_path):
        """After a prior scan's calibration is persisted to settings.json —
        the same way SseScanBus.hash_pool_measured / read_knee_measured
        write it via store_hash_pool_rates / store_read_knee — a second
        identical scan request must pick up the cached rates + knee instead
        of leaving them None/empty for the worker to re-measure."""
        import os
        from pathlib import Path

        from core.app_service.scan_runner import hash_pool_fingerprint, store_hash_pool_rates
        from infrastructure.settings import JsonSettings
        from scanner.autotune import store_read_knee

        settings = JsonSettings(tmp_path / "settings.json")

        body = _valid_scan_body()
        fp = hash_pool_fingerprint(
            {label: Path(p) for label, p in body["sources"].items()},
            body.get("recursive_map", {}),
            os.cpu_count() or 4,
        )
        rates = {
            "thread_per_file": 0.001,
            "process_per_file": 0.0005,
            "spawn": 0.1,
            "group_per_pair": 0.0001,
            "group_bk_per_candidate": 0.0002,
        }
        store_hash_pool_rates(settings, fp, rates)
        store_read_knee(settings, r"\\NAS", 2)

        captured = {}

        def _capture(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            captured["config"] = config
            bus.finished("/fake/out.sqlite")

        with _scans_by(_capture):
            resp = client.post("/api/scan", json=body)
        assert resp.status_code == 201

        config = captured["config"]
        assert config.hash_pool == "auto"
        assert config.hash_pool_rates == rates
        assert config.autotune_knees.get(r"\\NAS", {}).get("knee") == 2

    def test_fingerprint_symmetry_with_scan_runner_write_side(self, tmp_path):
        """The lookup key resolved_with() computes on the READ side must
        exactly equal the key SseScanBus.hash_pool_measured computes on the
        WRITE side (scan.py:165-184, from the ScanConfig that to_config()
        built from this same request). If the two keys diverge, a rate
        persisted after a real scan would never be found on the next one —
        exactly the bug this test would have caught."""
        import os

        from core.app_service.scan_runner import hash_pool_fingerprint
        from infrastructure.settings import JsonSettings

        from app.web.models import WebScanRequest

        req = WebScanRequest(
            sources={"D": "/fake/photos", "N": "//nas/share"},
            output_path="/fake/out.sqlite",
            recursive_map={"D": True},
        )

        # Write-side key: what the bus computes from to_config()'s ScanConfig.
        config = req.to_config()
        write_fp = hash_pool_fingerprint(
            config.sources, config.recursive_map, os.cpu_count() or 4
        )

        settings = JsonSettings(tmp_path / "settings.json")
        settings.set("scan.hash_pool_cache", {write_fp: {"marker": True}})
        settings.save()

        # Read-side: resolved_with()'s internal lookup against the same file.
        resolved = req.resolved_with(JsonSettings(tmp_path / "settings.json"))
        assert resolved.hash_pool_rates == {"marker": True}

    def test_explicit_request_values_are_not_overridden(self, client, tmp_path):
        """A request that already sets hash_pool / exif_workers /
        autotune_knees must keep those exact values even when settings.json
        holds different data — resolved_with() only fills UNSET fields."""
        from infrastructure.settings import JsonSettings
        from scanner.autotune import store_read_knee

        settings = JsonSettings(tmp_path / "settings.json")
        store_read_knee(settings, r"\\OTHER", 4)
        settings.set("scan.exif_workers", 9)
        settings.save()

        captured = {}

        def _capture(config, cancel_token, bus, _keep_thumbnail=None, shot_answers=None, known_files=None, keep_facts=None):
            captured["config"] = config
            bus.finished("/fake/out.sqlite")

        # exif_workers=1: ScanConfig.__post_init__ clamps to
        # max(1, min(4, cpu_count // 2)) — on a 4-vCPU CI runner the cap is 2,
        # so an explicit 4 would be clamped and the assertion would be
        # machine-dependent. 1 survives the clamp on every machine while still
        # proving settings.json's scan.exif_workers=9 did not override it.
        body = _valid_scan_body(
            hash_pool="thread",
            exif_workers=1,
            autotune_knees={r"\\MINE": {"knee": 1, "recipe": "2"}},
        )
        with _scans_by(_capture):
            resp = client.post("/api/scan", json=body)
        assert resp.status_code == 201

        config = captured["config"]
        assert config.hash_pool == "thread"
        # "thread" is not "auto" → no hash_pool_cache lookup is performed.
        assert config.hash_pool_rates is None
        assert config.exif_workers == 1
        assert config.autotune_knees == {r"\\MINE": {"knee": 1, "recipe": "2"}}


class TestConfirmBelowResolution:
    """PR-3 — the auto-select confirm threshold on POST /api/scan. An unset
    request reads scan.auto_select.confirm_below from settings; an explicit
    request value wins; a junk value is refused at the boundary."""

    @staticmethod
    def _settings(confirm_below):
        from unittest.mock import MagicMock

        settings = MagicMock()
        settings.get.side_effect = lambda key, default=None: {
            "scan.auto_select.confirm_below": confirm_below,
        }.get(key, default)
        return settings

    def test_unset_request_reads_settings(self):
        from app.web.models import WebScanRequest

        req = WebScanRequest(sources={"D": "/x"}, output_path="/o.sqlite")
        resolved = req.resolved_with(self._settings("medium"))
        assert resolved.auto_select_confirm_below == "medium"

    def test_explicit_value_wins_over_settings(self):
        from app.web.models import WebScanRequest

        req = WebScanRequest(
            sources={"D": "/x"},
            output_path="/o.sqlite",
            auto_select_confirm_below="high",
        )
        resolved = req.resolved_with(self._settings("medium"))
        assert resolved.auto_select_confirm_below == "high"

    def test_invalid_value_is_422(self, client):
        body = _valid_scan_body(auto_select_confirm_below="junk")
        resp = client.post("/api/scan", json=body)
        assert resp.status_code == 422


class TestRuleTogglesResolution:
    """PR-4a — the auto-select rule toggles on POST /api/scan. An unset request
    reads scan.auto_select.rules from settings; a partial explicit object merges
    over the defaults; unknown ids and non-bool values are refused with 422."""

    @staticmethod
    def _settings(rules):
        from unittest.mock import MagicMock

        settings = MagicMock()
        settings.get.side_effect = lambda key, default=None: {
            "scan.auto_select.rules": rules,
        }.get(key, default)
        return settings

    def test_unset_request_reads_settings(self):
        from app.web.models import WebScanRequest

        req = WebScanRequest(sources={"D": "/x"}, output_path="/o.sqlite")
        resolved = req.resolved_with(self._settings({"B4": False}))
        assert resolved.auto_select_rules["B4"] is False
        assert resolved.auto_select_rules["B3"] is True

    def test_explicit_partial_merges_over_defaults(self):
        from app.web.models import WebScanRequest

        req = WebScanRequest(
            sources={"D": "/x"},
            output_path="/o.sqlite",
            auto_select_rules={"B3": False},
        )
        resolved = req.resolved_with(self._settings({"B4": False}))
        assert resolved.auto_select_rules == {
            "B3": False, "B4": True, "B5": True, "B6": True, "B7": False,
        }

    def test_the_retired_b8_is_accepted_and_the_other_rules_count(self, client):
        """Catches: a scan from a page of before is refused, or its other rules are lost."""
        got = []

        def _capture(config, cancel_token, bus, *_args, **_named):
            got.append(config.auto_select_rules.to_dict())
            bus.finished("/fake/out.sqlite")

        sent = {"B3": False, "B4": True, "B5": True, "B6": True, "B7": False, "B8": False}
        with _scans_by(_capture):
            assert client.post("/api/scan", json=_valid_scan_body(auto_select_rules=sent)).status_code == 201
        assert got == [{"B3": False, "B4": True, "B5": True, "B6": True, "B7": False}]

    def test_unknown_rule_id_is_422(self, client):
        body = _valid_scan_body(auto_select_rules={"B9": True})
        resp = client.post("/api/scan", json=body)
        assert resp.status_code == 422

    def test_non_bool_rule_value_is_422(self, client):
        for value in ("yes", 1):
            body = _valid_scan_body(auto_select_rules={"B3": value})
            resp = client.post("/api/scan", json=body)
            assert resp.status_code == 422, value

    def test_to_config_carries_rule_toggles(self):
        from app.web.models import WebScanRequest
        from core.services.auto_select_rules import RuleToggles

        req = WebScanRequest(
            sources={"D": "/x"},
            output_path="/o.sqlite",
            auto_select_rules={"B5": False},
        )
        config = req.resolved_with(self._settings(None)).to_config()
        assert isinstance(config.auto_select_rules, RuleToggles)
        assert config.auto_select_rules.b5 is False


class TestExifWorkersResolution:
    """WebScanRequest.resolved_with() exif_workers read-back — unit-level,
    isolated from the route/registry machinery (mirrors scan_dialog.py's
    settings.get("scan.exif_workers", 2) + int()-coerce-or-2 fallback)."""

    def test_string_setting_is_coerced_to_int(self):
        from unittest.mock import MagicMock

        from app.web.models import WebScanRequest

        req = WebScanRequest(sources={"D": "/x"}, output_path="/o.sqlite")
        settings = MagicMock()
        settings.get.side_effect = lambda key, default=None: {
            "scan.exif_workers": "3",
        }.get(key, default)

        resolved = req.resolved_with(settings)
        assert resolved.exif_workers == 3

    def test_garbage_setting_falls_back_to_two(self):
        from unittest.mock import MagicMock

        from app.web.models import WebScanRequest

        req = WebScanRequest(sources={"D": "/x"}, output_path="/o.sqlite")
        settings = MagicMock()
        settings.get.side_effect = lambda key, default=None: {
            "scan.exif_workers": "not-a-number",
        }.get(key, default)

        resolved = req.resolved_with(settings)
        assert resolved.exif_workers == 2


# ---------------------------------------------------------------------------
# 7. Cross-import guard: the shared layers do not import app.web
# ---------------------------------------------------------------------------

class TestCrossImportGuard:
    def test_shared_layers_do_not_import_app_web(self, tmp_path):
        """Verify the one-directional import constraint: app/web must not be
        imported by app/viewmodels/**, core/**, or infrastructure/**.

        Grep all .py files in those trees for 'from app.web' or 'import app.web'.
        """
        import re
        from pathlib import Path

        repo_root = Path(__file__).parent.parent

        search_roots = [
            repo_root / "app" / "viewmodels",
            repo_root / "core",
            repo_root / "infrastructure",
        ]

        pattern = re.compile(r"(from\s+app\.web|import\s+app\.web)")
        violations: list[str] = []

        for root in search_roots:
            if not root.exists():
                continue
            for py_file in root.rglob("*.py"):
                text = py_file.read_text(encoding="utf-8", errors="replace")
                if pattern.search(text):
                    violations.append(str(py_file))

        assert violations == [], (
            "These files import app.web — violates the one-directional constraint:\n"
            + "\n".join(f"  {v}" for v in violations)
        )


# ---------------------------------------------------------------------------
# 8. Near-duplicate threshold bounds at the HTTP trust boundary (#876)
# ---------------------------------------------------------------------------

class TestNearDupThresholdBounds:
    """``POST /api/scan`` refuses a near-duplicate threshold below 2.

    ``classify`` groups near-duplicates on ``0 < distance <= threshold``
    (``scanner/dedup.py``), and a photographic pHash always carries exactly
    32 of its 64 bits, so every pairwise Hamming distance is even (0 of
    86_400 measured distances were odd —
    ``docs/audits/visual-autoselect-feasibility.md`` section 3c). A
    ``threshold`` of 1 therefore admits nothing: the scan runs to completion
    and reports "no near-duplicates found", which is a lie rather than an
    error. #823 removed that from both dialogs; #876 moves the guard to the
    API, which is the actual trust boundary — a scripted or hand-rolled
    client never goes through a dialog.

    These assert the model, not the route handler: FastAPI validates the
    body against ``WebScanRequest`` *before* invoking ``start_scan``, so the
    bound is what the model declares. The one route-level test below stays
    on the rejection path for the same reason — a 422 is produced before the
    handler's ``run_in_executor`` settings read, so no executor is involved
    (project rule: never combine ``TestClient`` with a ``run_in_executor``
    path).
    """

    def _request(self, **overrides):
        from app.web.models import WebScanRequest

        return WebScanRequest(**_valid_scan_body(**overrides))

    @pytest.mark.parametrize("field", ["threshold", "dhash_threshold"])
    def test_one_is_rejected_naming_the_floor(self, field):
        """1 must not reach ``classify`` — and the error must say why not."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError) as excinfo:
            self._request(**{field: 1})

        errors = excinfo.value.errors()
        assert [e["loc"] for e in errors] == [(field,)], (
            f"expected exactly one error on {field!r}, got {errors!r}"
        )
        assert errors[0]["ctx"]["ge"] == 2
        assert "greater than or equal to 2" in errors[0]["msg"], (
            f"the 422 must name the floor so a scripted client can fix its "
            f"request; got {errors[0]['msg']!r}"
        )

    @pytest.mark.parametrize("field", ["threshold", "dhash_threshold"])
    @pytest.mark.parametrize("value", [2, 20])
    def test_floor_and_ceiling_are_accepted(self, field, value):
        """The whole advertised 2-20 range still reaches ``ScanConfig``."""
        config = self._request(**{field: value}).to_config()
        assert getattr(config, field) == value

    @pytest.mark.parametrize("field", ["threshold", "dhash_threshold"])
    def test_above_ceiling_is_rejected(self, field):
        """21 is outside what either dialog offers; the API agrees."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError) as excinfo:
            self._request(**{field: 21})
        assert excinfo.value.errors()[0]["ctx"]["le"] == 20

    @pytest.mark.parametrize("value", [0, 100])
    def test_mean_colour_gate_keeps_its_own_range(self, value):
        """The mean-colour gate is a different predicate — do not fence it.

        It is an L2 distance over mean colours where 0 legitimately means
        "off" and 100 is the documented top of its range; applying the
        near-duplicate bound to it would reject two settings both clients
        still offer.
        """
        config = self._request(mean_color_threshold=value).to_config()
        assert config.mean_color_threshold == value

    def test_post_scan_with_threshold_one_returns_422(self, client):
        """The wire contract, not just the model: a real POST is refused.

        Rejected during body validation, so ``start_scan`` — and its
        ``run_in_executor`` settings read — never runs.
        """
        resp = client.post("/api/scan", json=_valid_scan_body(threshold=1))

        assert resp.status_code == 422
        detail = resp.json()["detail"]
        assert any(
            d["loc"][-1] == "threshold"
            and "greater than or equal to 2" in d["msg"]
            for d in detail
        ), f"422 body does not name the floor for 'threshold': {detail!r}"

    def test_openapi_schema_advertises_the_shared_bounds(self, client):
        """Generated clients read the bound off /openapi.json, so pin it.

        The values must come from the one shared definition in
        ``core.app_service.dtos`` — the whole point of #876's move out of
        ``app/views/`` is that the API and the Qt dialog cannot drift.
        """
        from core.app_service.dtos import (
            NEAR_DUP_THRESHOLD_MAX,
            NEAR_DUP_THRESHOLD_MIN,
        )

        props = client.get("/openapi.json").json()["components"]["schemas"][
            "WebScanRequest"
        ]["properties"]
        for field in ("threshold", "dhash_threshold"):
            assert props[field]["minimum"] == NEAR_DUP_THRESHOLD_MIN
            assert props[field]["maximum"] == NEAR_DUP_THRESHOLD_MAX
        assert "minimum" not in props["mean_color_threshold"]
