"""Wedged-exiftool rotation in the scan pipeline's EXIF consumer.

Seam: ``run_pipeline`` imports ``ExiftoolProcess`` and ``batch_read_extracts``
from ``scanner.exif`` at call time, so monkeypatching those module attributes
reaches the real consumer thread. PNG inputs skip the in-memory JPEG path, so
every record goes through ``exif_queue`` and the exiftool consumer.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from core.app_service import scan_runner
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.scan_runner import run_pipeline
from scanner.media_extract import MediaExtract

_FAKE_EXIF_DATE = datetime(2021, 5, 6, 7, 8, 9)


# Small exiftool requests: the same full queue and second request with a tenth of
# the files. The queue then holds 100 records at one worker.
_BATCH = 50


@pytest.fixture(autouse=True)
def _small_batches(monkeypatch):
    monkeypatch.setattr(scan_runner, "_EXIF_BATCH_FILES", _BATCH)


class _SpyBus:
    def __init__(self) -> None:
        self.logs: list[str] = []
        self.failed_msgs: list[str] = []

    def log(self, msg: str) -> None:
        self.logs.append(msg)

    def stage(self, *_a, **_kw) -> None:
        pass

    def failed(self, msg: str) -> None:
        self.failed_msgs.append(msg)

    def finished(self, _output_path: str) -> None:
        pass

    def completed_empty(self) -> None:
        pass

    def pool_measured(self, *_a, **_kw) -> None:
        pass

    def knee_measured(self, *_a, **_kw) -> None:
        pass


def _write_png(path: Path, shade: int) -> None:
    Image.new("RGB", (8, 8), (shade % 256, 0, 0)).save(path, "PNG")


def _install_fake_exiftool(monkeypatch, on_batch, on_construct=None):
    """Replace the exiftool seam with a recorder.

    ``on_batch(call_no, proc, paths)`` runs before every batch read and may
    raise. ``on_construct(attempt_no)`` runs before every ``ExiftoolProcess()``
    and may raise. Returns ``(created_procs, calls)``; ``calls`` holds
    ``(call_no, proc_index, paths)`` for every batch attempt.
    """
    import scanner.exif as _exif

    created: list = []
    calls: list = []

    class _FakeProcess:
        def __init__(self) -> None:
            if on_construct is not None:
                on_construct(len(created) + 1)
            self.index = len(created)
            self.closed = False
            self.killed = False
            created.append(self)

        def close(self) -> None:
            self.closed = True

        def kill(self) -> None:
            self.killed = True
            self.closed = True

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            self.close()

    def _fake_batch_read(paths, et, chunk_size=500):
        calls.append((len(calls) + 1, et.index, list(paths)))
        on_batch(len(calls), et, list(paths))
        return {
            p: MediaExtract(
                path=p, extracted_by={"exiftool"}, exif_date=_FAKE_EXIF_DATE
            )
            for p in paths
        }

    monkeypatch.setattr(_exif, "ExiftoolProcess", _FakeProcess)
    monkeypatch.setattr(_exif, "batch_read_extracts", _fake_batch_read)
    return created, calls


def _run_scan(
    tmp_path: Path, count: int, timeout: float = 60.0, token=None, bus=None
):
    """Run the real pipeline over ``count`` PNGs in a thread.

    Returns ``(rows, bus, finished)``; ``finished`` is False when the scan
    did not return within ``timeout`` (a deadlock).
    """
    from core.app_service.cancel_token import _CancelToken

    token = token or _CancelToken()
    bus = bus or _SpyBus()
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    for i in range(count):
        _write_png(src / f"img{i:05d}.png", i)
    out = tmp_path / "manifest.sqlite"
    config = ScanConfig(
        sources={"src": src},
        output_path=out,
        recursive_map={"src": False},
        workers=1,
        exif_workers=1,
        hash_pool="thread",
    )
    errors: list[BaseException] = []

    def _target() -> None:
        try:
            run_pipeline(config, token, bus)
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    worker = threading.Thread(target=_target, daemon=True)
    worker.start()
    worker.join(timeout)
    finished = not worker.is_alive()
    if errors:
        raise errors[0]
    # A cancelled run writes no manifest; only read rows from a completed run.
    rows = _manifest_rows(out) if finished and not token() else []
    return rows, bus, finished


def _manifest_rows(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT source_path, shot_date FROM migration_manifest"
            ).fetchall()
        ]
    finally:
        conn.close()


def _has_fake_date(row: dict) -> bool:
    return bool(row["shot_date"]) and row["shot_date"].startswith("2021-05-06")


class TestWedgedExiftoolRotation:
    def test_timeout_on_batch_rotates_and_retries_same_batch(
        self, tmp_path, monkeypatch
    ):
        """A stalled read costs only its own file: the wedged process is closed,
        the files after it resume on a fresh exiftool, and every other record
        gets its EXIF data."""

        def _on_batch(call_no, _proc, paths):
            if call_no == 1:
                raise _wedge_on(paths, 0)

        created, calls = _install_fake_exiftool(monkeypatch, _on_batch)

        rows, bus, finished = _run_scan(tmp_path, 3)

        assert finished, "scan must finish after a wedged exiftool"
        assert bus.failed_msgs == []
        assert len(created) == 2, f"expected original + one rotation; got {len(created)}"
        assert created[0].closed, "the wedged process must be closed on rotation"
        assert [c[1] for c in calls] == [0, 1], (
            f"the rest of the batch must resume on the fresh process; calls={calls!r}"
        )
        assert calls[1][2] == calls[0][2][1:], "resume must skip the wedged file"
        assert len(rows) == 3
        assert sum(_has_fake_date(r) for r in rows) == 2, "only the wedged file lacks EXIF"

    def test_batch_failing_twice_is_recorded_and_later_batch_uses_rotated_proc(
        self, tmp_path, monkeypatch
    ):
        """Two wedges on the first full batch each cost one file: those two
        rows reach the manifest with no EXIF date, every other row is dated,
        and the next batch succeeds on the process rotated in last."""

        def _on_batch(call_no, _proc, paths):
            if call_no in (1, 2):
                raise _wedge_on(paths, 0)

        created, calls = _install_fake_exiftool(monkeypatch, _on_batch)

        rows, bus, finished = _run_scan(tmp_path, _BATCH + 1)

        assert finished, "scan must finish when reads keep wedging"
        assert bus.failed_msgs == []
        assert len(rows) == _BATCH + 1, f"all records must reach the manifest; got {len(rows)}"
        wedged = {str(calls[0][2][0]), str(calls[1][2][0])}
        dated = [r for r in rows if _has_fake_date(r)]
        undated = [r for r in rows if not _has_fake_date(r)]
        assert {r["source_path"] for r in undated} == wedged
        assert len(dated) == _BATCH - 1, f"every other file must be dated; dated={len(dated)}"
        assert calls[-1][1] == len(created) - 1, (
            "the later batch must run on the most recently rotated process"
        )

    def test_consumer_survives_full_queue_when_every_read_times_out(
        self, tmp_path, monkeypatch
    ):
        """Deadlock regression: every exiftool call times out and there are
        more exif-routed records than ``_EXIF_QUEUE_MAXSIZE`` (100 at one
        worker). Before the fix the consumer died after its first batch and
        the HASH stage blocked forever on ``exif_queue.put``."""

        def _on_batch(_call_no, _proc, paths):
            raise _wedge_on(paths, 0)

        _install_fake_exiftool(monkeypatch, _on_batch)

        rows, _bus, finished = _run_scan(tmp_path, 160, timeout=60.0)

        assert finished, "scan deadlocked: the exif consumer stopped draining"
        assert len(rows) == 160

    def test_replacement_that_cannot_start_degrades_past_queue_capacity(
        self, tmp_path, monkeypatch
    ):
        """Degrade branch: the replacement exiftool cannot start, and there are
        more records than ``_EXIF_QUEUE_MAXSIZE``. The consumer must drain and
        discard, so producers never block; every row still reaches the manifest."""

        def _on_batch(_call_no, _proc, paths):
            raise _wedge_on(paths, 0)

        def _on_construct(attempt):
            if attempt == 2:
                raise OSError("exiftool.exe vanished")

        created, _calls = _install_fake_exiftool(
            monkeypatch, _on_batch, _on_construct
        )

        rows, _bus, finished = _run_scan(tmp_path, 160, timeout=60.0)

        assert finished, "scan deadlocked after the replacement failed to start"
        assert len(created) == 1, f"no process may start after a failed rotation; got {len(created)}"
        assert len(rows) == 160

    def test_non_timeout_batch_error_is_recorded_and_next_batch_works(
        self, tmp_path, monkeypatch
    ):
        """A non-timeout error from a batch: its rows are recorded signal-less,
        the process is rotated, and the next batch succeeds on the new one."""

        def _on_batch(call_no, _proc, _paths):
            if call_no == 1:
                raise ValueError("malformed exiftool output")

        created, calls = _install_fake_exiftool(monkeypatch, _on_batch)

        rows, bus, finished = _run_scan(tmp_path, _BATCH + 1)

        assert finished
        assert bus.failed_msgs == []
        assert len(created) == 2, f"expected one rotation; got {len(created)}"
        assert calls[1][1] == 1, "the next batch must run on the rotated process"
        assert len(rows) == _BATCH + 1
        assert sum(1 for r in rows if not _has_fake_date(r)) == _BATCH
        assert sum(1 for r in rows if _has_fake_date(r)) == 1

    def test_cancel_kill_never_starts_a_replacement_process(
        self, tmp_path, monkeypatch
    ):
        """#561 — a cancel kills the live exiftool. The batch that then fails on
        the dead pipe must not rotate into a new process nothing will kill."""
        from core.app_service.cancel_token import _CancelToken

        token = _CancelToken()

        def _on_batch(_call_no, proc, _paths):
            token.request()
            for _ in range(500):  # wait (<= 5 s) for the cancel kill sweep
                if proc.killed:
                    break
                time.sleep(0.01)
            raise OSError(22, "Invalid argument")

        created, _calls = _install_fake_exiftool(monkeypatch, _on_batch)

        rows, bus, finished = _run_scan(tmp_path, 110, token=token)

        assert finished, "cancelled scan must return"
        assert len(created) == 1, (
            f"cancel must not start a replacement process; got {len(created)}"
        )
        assert "Scan cancelled." in bus.failed_msgs

    def test_second_process_raising_runtime_error_does_not_hang(
        self, tmp_path, monkeypatch
    ):
        """A non-OSError from creating the replacement must degrade, not kill
        the consumer with items still in flight."""

        def _on_batch(_call_no, _proc, paths):
            raise _wedge_on(paths, 0)

        def _on_construct(attempt):
            if attempt == 2:
                raise RuntimeError("can't start new thread")

        created, _calls = _install_fake_exiftool(
            monkeypatch, _on_batch, _on_construct
        )

        rows, _bus, finished = _run_scan(tmp_path, 3)

        assert finished, "scan hung after a RuntimeError from the replacement"
        assert len(created) == 1
        assert len(rows) == 3

    def test_failure_after_sentinel_does_not_wait_for_a_second_sentinel(
        self, tmp_path, monkeypatch
    ):
        """The final flush (after the sentinel) raises from the bus. The consumer
        must exit instead of draining for a sentinel that never comes."""

        import core.app_service.scan_runner as _sr

        real_emit = _sr._emit_stage

        def _emit_raises_on_exif_progress(bus, tracker, completed, total, **kw):
            # Deterministic stand-in for a bus failure on the final exif flush
            # (the real emit is throttled, so it may never reach the bus).
            on_consumer = threading.current_thread().name.startswith("exif-consumer")
            if on_consumer and tracker.stage_name == "EXIFTOOL" and completed > 0:
                raise RuntimeError("bus emit failed")
            return real_emit(bus, tracker, completed, total, **kw)

        monkeypatch.setattr(_sr, "_emit_stage", _emit_raises_on_exif_progress)

        def _on_batch(_call_no, _proc, _paths):
            return None

        _install_fake_exiftool(monkeypatch, _on_batch)

        rows, _bus, finished = _run_scan(tmp_path, 3)

        assert finished, "consumer waited for a second sentinel after a crash"
        assert len(rows) == 3


def _wedge_on(paths, idx: int):
    """The ``ExiftoolBatchTimeout`` ``_execute_in_batches`` raises when
    ``paths[idx]`` wedges: parsed records for the files before it, then the
    wedged path, then the files after it."""
    from scanner.exif import ExiftoolBatchTimeout

    done = list(paths[:idx])
    return ExiftoolBatchTimeout(
        f"exiftool stdout idle for 300.0s reading {paths[idx]} (1 paths, 300.5s since -execute)",
        completed=[
            {"SourceFile": str(p), "EXIF:DateTimeOriginal": "2021:05:06 07:08:09"}
            for p in done
        ],
        completed_paths=done,
        failed_path=paths[idx],
        remaining=list(paths[idx + 1:]),
    )


class TestWedgeResumesFromFailedFile:
    def test_one_wedge_costs_one_file_and_one_rotation(self, tmp_path, monkeypatch):
        """Wedge on the 3rd of 5 files. Master re-runs all five on a fresh
        process; now the 2 files before it are kept, the wedged one is
        exif-missing, and only the 2 after it are re-read."""

        def _on_batch(call_no, _proc, paths):
            if call_no == 1:
                raise _wedge_on(paths, 2)

        created, calls = _install_fake_exiftool(monkeypatch, _on_batch)

        rows, bus, finished = _run_scan(tmp_path, 5)

        assert finished, "scan must finish after one wedge"
        assert bus.failed_msgs == []
        assert len(created) == 2, f"one wedge = one rotation; got {len(created)}"
        assert len(calls) == 2, f"resume is one more read, not a retry; calls={calls!r}"
        batch = calls[0][2]
        assert calls[1][2] == batch[3:], "resume must start after the wedged file"
        wedged = str(batch[2])
        assert [r["source_path"] for r in rows if not _has_fake_date(r)] == [wedged]
        assert sum(_has_fake_date(r) for r in rows) == 4
        name = Path(wedged).name
        assert any(
            f"exiftool wedged reading {name}" in m and "resuming with 2 files" in m
            for m in bus.logs
        ), f"log must name the wedged file; logs={bus.logs!r}"

    def test_two_wedges_in_one_batch_cost_two_files_and_two_rotations(
        self, tmp_path, monkeypatch
    ):
        """Wedge on file 2 of 5, then on file 2 of the remaining 3. Three files
        get EXIF, two are exif-missing, and the summary counts both wedges."""

        def _on_batch(call_no, _proc, paths):
            if call_no in (1, 2):
                raise _wedge_on(paths, 1)

        created, calls = _install_fake_exiftool(monkeypatch, _on_batch)

        rows, bus, finished = _run_scan(tmp_path, 5)

        assert finished
        assert bus.failed_msgs == []
        assert len(created) == 3, f"two wedges = two rotations; got {len(created)}"
        batch = calls[0][2]
        assert calls[1][2] == batch[2:], f"calls={calls!r}"
        assert calls[2][2] == batch[4:], f"calls={calls!r}"
        undated = {r["source_path"] for r in rows if not _has_fake_date(r)}
        assert undated == {str(batch[1]), str(batch[3])}
        assert sum(_has_fake_date(r) for r in rows) == 3
        assert any(m.startswith("  EXIF done") and "2 wedged" in m for m in bus.logs)

    def test_cancel_during_resume_rotation_starts_no_replacement(
        self, tmp_path, monkeypatch
    ):
        """Cancel lands on the second wedge. The rotation must not start a
        process nothing will kill: every process created is closed, and no
        third read happens. Master would re-read the whole batch instead."""
        token = _CancelToken()

        def _on_batch(call_no, _proc, paths):
            if call_no == 1:
                raise _wedge_on(paths, 1)
            token.request()
            raise _wedge_on(paths, 0)

        created, calls = _install_fake_exiftool(monkeypatch, _on_batch)

        _rows, _bus, finished = _run_scan(tmp_path, 5, token=token)

        assert finished, "cancelled scan must return"
        assert len(created) == 2, f"cancel must not rotate again; got {len(created)}"
        assert all(p.closed for p in created), "every exiftool must be closed"
        assert len(calls) == 2, f"no read after the cancel; calls={calls!r}"
        assert calls[1][2] == calls[0][2][2:], "resume uses the remaining files only"

    def test_flushed_batch_logs_exif_progress_and_a_final_summary(
        self, tmp_path, monkeypatch
    ):
        _install_fake_exiftool(monkeypatch, lambda *_a: None)

        _rows, bus, finished = _run_scan(tmp_path, 3)

        assert finished
        assert any(m.startswith("  EXIF ") and " read (" in m for m in bus.logs), (
            f"no EXIF progress line after the flushed batch; logs={bus.logs!r}"
        )
        assert any(m.startswith("  EXIF done") for m in bus.logs)

    def test_replacement_failing_after_a_wedge_records_the_rest_and_finishes(
        self, tmp_path, monkeypatch
    ):
        """Wedge on file 0 of 5, then the replacement cannot start. Exactly one
        process is ever created, all five rows still reach the manifest, and
        the scan finishes instead of hanging on the drained queue."""

        def _on_batch(_call_no, _proc, paths):
            raise _wedge_on(paths, 0)

        def _on_construct(attempt):
            if attempt == 2:
                raise OSError("exiftool.exe vanished")

        created, _calls = _install_fake_exiftool(monkeypatch, _on_batch, _on_construct)

        rows, bus, finished = _run_scan(tmp_path, 5)

        assert finished, "scan hung after a failed replacement"
        assert len(created) == 1, f"no process may start after a failed rotation; got {len(created)}"
        assert len(rows) == 5
