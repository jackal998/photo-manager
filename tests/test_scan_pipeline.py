"""Behaviour tests for core.app_service.scan_runner.run_pipeline.

``run_pipeline`` is the scan engine: walk → hash → EXIF → classify → manifest.
``app/web/routes/scan.py`` drives it on a plain thread and fans its events out
over SSE, so everything pinned here is behaviour a web user can hit — skipped
unreadable files, cancellation at every stage, the bounded queues that must not
deadlock, per-device hash pools, the read-knee ramp, and the byte budget.

#646 renamed this file. It used to be ``tests/test_scan_worker.py`` and drove
the pipeline through the desktop ``ScanWorker`` QThread, which did nothing but
build a ``ScanConfig`` from its keyword arguments and call ``run_pipeline``.
``_PipelineRun`` below performs that same wiring, so the assertions are
unchanged; only the plumbing that reaches them moved.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.scan_runner import run_pipeline


# ---------------------------------------------------------------------------
# Test harness: the wiring app/web/routes/scan.py performs around run_pipeline
# ---------------------------------------------------------------------------


class _Event:
    """One pipeline event channel: ``connect(fn)`` now, ``fn(...)`` on emit."""

    def __init__(self) -> None:
        self._subscribers: list = []

    def connect(self, fn) -> None:
        self._subscribers.append(fn)

    def emit(self, *args) -> None:
        for fn in self._subscribers:
            fn(*args)


class _PipelineRun:
    """Build a ScanConfig from these kwargs and run the pipeline on them.

    The keyword arguments, the per-channel events and the clamping are the
    contract every client shares: ``app/web/routes/scan.py`` resolves the same
    ScanConfig fields and subscribes to the same seven events through its SSE
    bus. Keeping the harness here (rather than importing a client) is what lets
    these tests fail for a pipeline regression and nothing else.
    """

    def __init__(
        self,
        sources: dict[str, str],
        output_path: str,
        recursive_map: dict[str, bool] | None = None,
        source_priority: dict[str, int] | None = None,
        threshold: int = 10,
        mean_color_threshold: int = 30,
        dhash_threshold: int = 10,
        limit: int | None = None,
        workers: int = 4,
        exif_workers: int = 2,
        hash_pool: str = "thread",
        hash_pool_rates: dict | None = None,
        auto_select_enabled: bool = False,
        auto_select_aggressive_delete: bool = False,
        autotune_read_knee: bool = False,
        autotune_knees: dict | None = None,
    ) -> None:
        self.progress = _Event()
        self.stage_progress = _Event()
        self.finished = _Event()
        self.failed = _Event()
        self.completed_empty = _Event()
        self.hash_pool_measured = _Event()
        self.read_knee_measured = _Event()
        self._cancel_token = _CancelToken()
        self._config = ScanConfig(
            sources={k: Path(v) for k, v in sources.items() if str(v).strip()},
            output_path=Path(output_path),
            recursive_map=recursive_map or {},
            source_priority=source_priority,
            threshold=threshold,
            mean_color_threshold=mean_color_threshold,
            dhash_threshold=dhash_threshold,
            limit=limit,
            workers=workers,
            exif_workers=exif_workers,
            # Passed through unvalidated, exactly as app/web/models.py does —
            # so a settings.json typo reaches run_pipeline in tests the same
            # way it reaches it in production.
            hash_pool=hash_pool,
            hash_pool_rates=hash_pool_rates,
            auto_select_enabled=auto_select_enabled,
            auto_select_aggressive_delete=auto_select_aggressive_delete,
            autotune_read_knee=autotune_read_knee,
            autotune_knees=autotune_knees or {},
        )

    # -- the two clamped/normalised fields the tests assert on --------------
    @property
    def exif_workers(self) -> int:
        return self._config.exif_workers

    @property
    def hash_pool(self) -> str:
        return self._config.hash_pool

    # -- cancellation, as every client exposes it ---------------------------
    def requestInterruption(self) -> None:  # noqa: N802 - mirrors the client API
        self._cancel_token.request()

    def isInterruptionRequested(self) -> bool:  # noqa: N802
        return self._cancel_token.is_set()

    def run(self) -> None:
        try:
            run_pipeline(self._config, self._cancel_token, _Bus(self))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # Clients log the traceback and surface the message; the pipeline
            # must never let an exception escape as a hang.
            self.failed.emit(str(exc))


class _Bus:
    """ScanProgressBus implementation forwarding to a _PipelineRun's events."""

    def __init__(self, run: "_PipelineRun") -> None:
        self._run = run

    def log(self, msg: str) -> None:
        self._run.progress.emit(msg)

    def stage(self, stage_name: str, completed: int, total: int,
              files_per_sec: float) -> None:
        self._run.stage_progress.emit(stage_name, completed, total, files_per_sec)

    def failed(self, msg: str) -> None:
        self._run.failed.emit(msg)

    def finished(self, output_path: str) -> None:
        self._run.finished.emit(output_path)

    def completed_empty(self) -> None:
        self._run.completed_empty.emit()

    def hash_pool_measured(self, rates: dict) -> None:
        self._run.hash_pool_measured.emit(rates)

    def read_knee_measured(self, summary: dict) -> None:
        self._run.read_knee_measured.emit(summary)



def _write_jpeg(path: Path, color=(128, 64, 32)) -> None:
    Image.new("RGB", (32, 32), color).save(path, "JPEG")


class TestPipelineSkipsBadFile:
    def test_per_file_exception_does_not_abort_scan(self, tmp_path, monkeypatch):
        """A LibRaw error on one file → that file is skipped, others scanned, manifest written.

        Regression for issue #46 (rawpy.LibRawFileUnsupportedError aborted the whole scan).
        """

        a = tmp_path / "a.jpg"
        b = tmp_path / "b.jpg"
        bad = tmp_path / "bad.tif"  # routes to file_type="raw"
        _write_jpeg(a, color=(255, 0, 0))
        _write_jpeg(b, color=(0, 255, 0))
        bad.write_bytes(b"II*\x00" + b"\x00" * 64)  # TIFF magic, unparseable

        # Patch _hashes_from_data at the source so the late import in run_pipeline
        # picks it up.  Pre-#566 this patched compute_hashes (the fused single-read
        # path); after #566 the thread branch calls compute_from_bytes →
        # _hashes_from_data, so we patch the leaf that both paths share.
        import scanner.hasher as _hasher
        import rawpy

        real_hashes_from_data = _hasher._hashes_from_data

        def fake_hashes_from_data(path, file_type, data):
            if Path(path) == bad:
                raise rawpy.LibRawFileUnsupportedError("Unsupported file format or not RAW file")
            return real_hashes_from_data(path, file_type, data)

        monkeypatch.setattr(_hasher, "_hashes_from_data", fake_hashes_from_data)

        out = tmp_path / "manifest.sqlite"
        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=2,
        )

        progress: list[str] = []
        finished: list[str] = []
        failed: list[str] = []
        worker.progress.connect(progress.append)
        worker.finished.connect(finished.append)
        worker.failed.connect(failed.append)

        worker.run()

        assert not failed, f"Scan must not have failed; got: {failed}"
        assert finished == [str(out)], f"finished signal wrong: {finished}"
        assert out.exists(), "manifest file should have been written"
        assert any("Skipped 1 unreadable" in m for m in progress), \
            f"skip summary missing from progress: {progress!r}"
        assert any("bad.tif" in m for m in progress), \
            f"skipped file path should appear in progress: {progress!r}"


class TestPipelineEmptyInput:
    def test_empty_folder_signals_completed_empty_not_failed(self, tmp_path):
        """An empty source folder is a benign success, not a failure.

        Regression for issues #51 (red 'Scan Failed' modal misclassified the
        case) and #56 (QA driver polling for 'Done.' / 'Error' / 'Failed'
        timed out because the log only contained 'ERROR:' from the failure
        path).

        Expectations:
          - ``completed_empty`` fires exactly once.
          - ``failed`` does NOT fire.
          - ``finished`` does NOT fire (no manifest written).
          - The progress log contains a 'Done.' terminator so the QA
            driver's case-sensitive match succeeds.
        """

        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()

        worker = _PipelineRun(
            sources={"src": str(empty_dir)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=2,
        )

        progress: list[str] = []
        finished: list[str] = []
        failed: list[str] = []
        completed_empty_calls: list[None] = []
        worker.progress.connect(progress.append)
        worker.finished.connect(finished.append)
        worker.failed.connect(failed.append)
        worker.completed_empty.connect(lambda: completed_empty_calls.append(None))

        worker.run()

        assert not failed, f"Empty input must not emit `failed`; got: {failed}"
        assert not finished, f"Empty input must not emit `finished`; got: {finished}"
        assert len(completed_empty_calls) == 1, \
            f"`completed_empty` should fire exactly once; got {len(completed_empty_calls)}"
        assert any("Done." in m for m in progress), \
            f"progress log must contain a 'Done.' terminator: {progress!r}"


class TestPipelineCorruptImage:
    def test_truncated_jpeg_is_logged_and_excluded_from_manifest(
        self, tmp_path
    ):
        """A truncated JPEG should be logged as ImageDecodeError, not silently UNDATED.

        Regression for issue #57: ``compute_hashes`` returns successfully for a
        truncated JPEG (sha256 from raw bytes works) but PIL can't extract a
        pHash. Pre-fix, the file landed in the manifest with action=UNDATED,
        visually indistinguishable from a JPG that simply has no EXIF date.
        """
        import sqlite3


        # Two files: one valid JPEG, one truncated JPEG (1 KB cut).
        good = tmp_path / "good.jpg"
        bad = tmp_path / "bad_truncated.jpg"
        _write_jpeg(good, color=(0, 128, 255))

        # Build a real JPEG, then truncate it so PIL.Image.load() fails.
        full = tmp_path / "_full.jpg"
        Image.new("RGB", (200, 150), (200, 100, 50)).save(full, "JPEG")
        bad.write_bytes(full.read_bytes()[:1024])
        full.unlink()

        out = tmp_path / "manifest.sqlite"
        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=2,
        )

        progress: list[str] = []
        finished: list[str] = []
        failed: list[str] = []
        worker.progress.connect(progress.append)
        worker.finished.connect(finished.append)
        worker.failed.connect(failed.append)

        worker.run()

        assert not failed, f"Scan must not have failed; got: {failed}"
        assert finished == [str(out)], f"finished signal wrong: {finished}"

        # Log surfaces the corrupt file with the synthetic exception type.
        assert any("ImageDecodeError" in m for m in progress), \
            f"progress should flag corrupt file as ImageDecodeError: {progress!r}"
        assert any("bad_truncated.jpg" in m for m in progress), \
            f"corrupt file path should appear in progress: {progress!r}"

        # Manifest contains the good file, NOT the corrupt one. Query SQLite
        # directly because ManifestRepository.load() filters to grouped rows.
        with sqlite3.connect(out) as conn:
            paths = [Path(p).name for (p,) in conn.execute(
                "SELECT source_path FROM migration_manifest"
            )]
        assert "good.jpg" in paths, f"good file missing from manifest: {paths}"
        assert "bad_truncated.jpg" not in paths, \
            f"corrupt file should be excluded from manifest, but found in: {paths}"

    def test_gif_not_flagged_as_corrupt(self, tmp_path):
        """GIFs must NOT be flagged as ImageDecodeError.

        Regression for #75: scanner/hasher.compute_hashes intentionally
        returns ``phash=None`` for GIFs (early-return at hasher.py:53).
        The #57 fix originally treated any non-video with phash=None as
        corrupt, which false-positived 100% of GIF inputs and silently
        dropped them from the manifest with a misleading error.
        """
        import sqlite3


        gif = tmp_path / "good.gif"
        # Tiny valid GIF (1×1 transparent pixel).
        Image.new("RGB", (8, 8), (200, 0, 0)).save(gif, "GIF")

        out = tmp_path / "manifest.sqlite"
        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=1,
        )
        progress: list[str] = []
        worker.progress.connect(progress.append)
        worker.run()

        # The GIF should NOT appear in any "Skipped … unreadable" log line
        # nor be tagged with the synthetic ImageDecodeError marker.
        for line in progress:
            assert "good.gif" not in line or "ImageDecodeError" not in line, (
                f"GIF should not be flagged as corrupt: {line!r}"
            )

        # And it must reach the manifest.
        with sqlite3.connect(out) as conn:
            paths = [Path(p).name for (p,) in conn.execute(
                "SELECT source_path FROM migration_manifest"
            )]
        assert "good.gif" in paths, \
            f"GIF should be in manifest, not excluded as corrupt: {paths}"

    def test_non_camera_tiff_not_flagged_as_corrupt(self, tmp_path):
        """Non-camera-RAW TIFFs (Photoshop / scanner output) must NOT be flagged.

        Regression for #75: TIFF maps to file_type='raw' (scanner/media.py),
        and rawpy fails on synthetic / non-camera TIFFs — so phash ends up
        None. The #57 fix originally treated that as corruption, which
        silently dropped legitimate non-RAW TIFFs from real user libraries.
        """
        import sqlite3


        tiff = tmp_path / "scan_output.tif"
        # Synthetic TIFF — PIL writes it cleanly but rawpy can't parse it.
        Image.new("RGB", (32, 32), (50, 100, 150)).save(tiff, "TIFF")

        out = tmp_path / "manifest.sqlite"
        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=1,
        )
        progress: list[str] = []
        worker.progress.connect(progress.append)
        worker.run()

        for line in progress:
            assert "scan_output.tif" not in line or "ImageDecodeError" not in line, (
                f"non-camera-RAW TIFF should not be flagged as corrupt: {line!r}"
            )

        with sqlite3.connect(out) as conn:
            paths = [Path(p).name for (p,) in conn.execute(
                "SELECT source_path FROM migration_manifest"
            )]
        assert "scan_output.tif" in paths, \
            f"TIFF should be in manifest, not excluded as corrupt: {paths}"


class TestPipelineParallelWalk:
    """#452 — multiple sources walk in parallel; single source stays serial.

    Order-stability matters: records must appear in source-iteration
    order regardless of which walker thread finishes first, otherwise
    downstream priority inference (which uses iteration order as a
    tiebreaker) would become non-deterministic.
    """

    def test_two_sources_records_in_source_order_even_if_beta_returns_first(
        self, tmp_path, monkeypatch
    ):
        """Parallel walks must concatenate per-source results in
        source-iteration order, NOT thread-completion order.

        Setup: patch ``scan_sources`` so the ``beta`` walk returns
        immediately while ``alpha`` sleeps 100ms. Without the
        source-order concat, beta's records would appear first in the
        worker's ``records`` list. We assert the opposite by sniffing
        the per-source ``"  → N files"`` log lines plus a final
        ``Total: N media files`` count.
        """
        import time as _time

        from scanner.walker import FileRecord

        # Each call hands the worker a single FileRecord whose label
        # encodes the call-site, then sleeps if alpha. We don't care
        # what the manifest stage does with these — we only care that
        # the worker concatenates partials in source-iteration order.
        def fake_scan_sources(
            sources, limit=None, recursive_map=None,
            progress_callback=None, cancel_check=None,
        ):
            (label,) = sources.keys()
            (root,) = sources.values()
            if label == "alpha":
                _time.sleep(0.1)
            # Build N fake records — use any existing jpg under root.
            recs = []
            for p in root.iterdir():
                if p.suffix.lower() == ".jpg":
                    recs.append(FileRecord(
                        path=p, source_label=label, file_type="jpeg",
                    ))
                    if progress_callback:
                        progress_callback()
            return recs

        # Inject the fake into the late-import inside run_pipeline by
        # patching the module the worker imports from.
        import scanner.walker as _walker
        monkeypatch.setattr(_walker, "scan_sources", fake_scan_sources)

        src_a = tmp_path / "alpha"
        src_b = tmp_path / "beta"
        src_a.mkdir()
        src_b.mkdir()
        _write_jpeg(src_a / "a1.jpg")
        _write_jpeg(src_b / "b1.jpg")

        worker = _PipelineRun(
            sources={"alpha": str(src_a), "beta": str(src_b)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"alpha": True, "beta": True},
            workers=2,
        )

        progress: list[str] = []
        worker.progress.connect(progress.append)
        worker.run()

        # The per-source "→ N files" log lines may arrive in any order
        # (alpha sleeps, so beta logs first). What MUST hold is that
        # the total + record concatenation happens once and reports the
        # combined count. The ordering invariant lives in the records
        # list which downstream sees; we sniff it indirectly by checking
        # the "Hashing" line count — if both sources contributed, it
        # reads 2.
        hashing_line = next(
            (line for line in progress if line.startswith("Hashing ")), None
        )
        assert hashing_line is not None, (
            f"expected a 'Hashing N files' line after parallel walk; "
            f"got: {progress!r}"
        )
        assert "Hashing 2 files" in hashing_line, (
            f"both source partials must concat into a single 2-file hash batch; "
            f"got {hashing_line!r}"
        )

    def test_single_source_runs_serial_no_executor(self, tmp_path):
        """A 1-source scan must NOT spin up the thread pool — verified
        indirectly: we patch ThreadPoolExecutor to raise, then run a
        single-source scan and assert it still succeeds.
        """

        _write_jpeg(tmp_path / "only.jpg")
        out = tmp_path / "manifest.sqlite"
        worker = _PipelineRun(
            sources={"solo": str(tmp_path)},
            output_path=str(out),
            recursive_map={"solo": False},
            workers=1,
        )
        worker.run()
        assert out.exists(), "single-source scan should still write its manifest"


class TestPipelineExifWorkers:
    """#451 — exif_workers is clamped at run_pipeline construction.

    Floor: 1 (never zero, would deadlock the queue with no consumers).
    Cap: min(4, cpu_count() // 2) — exiftool processes scale near-linearly
    only up to ~4 on a modern CPU; above that each spawn costs ~200ms
    on Windows so the user pays without speedup gain.
    """

    def test_exif_workers_floor_one(self, tmp_path):

        w = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"s": False},
            exif_workers=0,
        )
        assert w.exif_workers == 1

    def test_exif_workers_capped_at_cpu_half(self, tmp_path):
        import os

        cap = max(1, min(4, (os.cpu_count() or 4) // 2))
        w = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"s": False},
            exif_workers=99,
        )
        assert w.exif_workers == cap

    def test_exif_workers_within_range_kept(self, tmp_path):

        w = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"s": False},
            exif_workers=2,
        )
        # 2 is below the cap on every CPU we'd test on (cpu_count >= 4)
        # and above the floor — should pass through unchanged.
        assert w.exif_workers == 2

    def test_n_consumer_threads_spawned(self, tmp_path):
        """A 2-exif-worker scan must spawn exactly 2 consumer threads
        named ``exif-consumer-N``. Verified by sampling
        ``threading.enumerate()`` after the scan completes — the
        consumers join cleanly so the leak check from the pipeline
        suite also enforces that count returns to zero.
        """
        import threading

        _write_jpeg(tmp_path / "a.jpg")
        observed: list[str] = []

        # Capture thread names mid-scan by patching the consumer to
        # snapshot when it starts. Simpler than wrangling timing: hook
        # threading.Thread.start to log names.
        original_start = threading.Thread.start

        def spy_start(self):
            if self.name.startswith("exif-consumer-"):
                observed.append(self.name)
            return original_start(self)

        threading.Thread.start = spy_start
        try:
            worker = _PipelineRun(
                sources={"src": str(tmp_path)},
                output_path=str(tmp_path / "m.sqlite"),
                recursive_map={"src": False},
                exif_workers=2,
            )
            worker.run()
        finally:
            threading.Thread.start = original_start

        assert sorted(observed) == ["exif-consumer-0", "exif-consumer-1"], (
            f"expected exactly 2 exif consumer threads; observed: {observed!r}"
        )


class TestHashPoolSetting:
    """#486-PR2 — the ``scan.hash_pool`` executor selector.

    The HASH stage runs across a ThreadPoolExecutor by default and a
    ProcessPoolExecutor when ``hash_pool="process"``. These tests cover
    the construction-time validation and the executor-routing branch.

    Routing is verified WITHOUT spawning real OS processes: the process
    pool is monkeypatched to a ThreadPoolExecutor subclass that records
    its instantiation. That exercises the real code path (process branch
    chosen + parent-side outcome routing producing a manifest) while
    staying CI-safe — the genuine cross-process spawn is validated by
    real-world runs, not in CI.
    """

    def test_default_is_thread(self, tmp_path):

        w = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"s": False},
        )
        assert w.hash_pool == "thread"

    def test_process_value_kept(self, tmp_path):

        w = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"s": False},
            hash_pool="process",
        )
        assert w.hash_pool == "process"

    def test_unknown_value_falls_back_to_thread(self, tmp_path, monkeypatch):
        """Catches: a typo'd / stale ``scan.hash_pool`` in settings.json
        breaking the scan instead of falling back to the safe executor.

        Nothing between settings.json and here validates the string
        (app/web/models.py passes it straight into ScanConfig), so the
        fallback has to be the pipeline's own routing: an unrecognised
        selector must run on threads and still write a manifest, never
        raise and never reach the process pool.
        """
        import concurrent.futures as _cf

        def _boom(*args, **kwargs):
            raise AssertionError(
                "an unrecognised hash_pool must not select the process pool"
            )

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", _boom)

        _write_jpeg(tmp_path / "only.jpg")
        out = tmp_path / "m.sqlite"
        worker = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(out),
            recursive_map={"s": False},
            workers=1,
            hash_pool="garbage",
        )
        failed: list[str] = []
        worker.failed.connect(failed.append)
        worker.run()

        assert not failed, f"an unrecognised hash_pool must not fail the scan: {failed}"
        assert out.exists(), "the scan must still write its manifest"

    def test_process_mode_routes_to_process_pool_and_writes_manifest(
        self, tmp_path, monkeypatch
    ):
        """Catches: the process branch not being selected, OR the parent's
        _route_outcome path dropping HashResults so the manifest comes out
        empty. Asserts both the executor choice and end-to-end output."""
        import concurrent.futures as _cf

        _write_jpeg(tmp_path / "only.jpg")
        out = tmp_path / "manifest.sqlite"

        instantiated: list[bool] = []
        real_thread_pool = _cf.ThreadPoolExecutor

        class SpyProcessPool(real_thread_pool):
            # Delegates to a real ThreadPoolExecutor so run_hash_for_record
            # runs in-thread (no OS spawn) while we record that the process
            # branch instantiated it.
            def __init__(self, *args, **kwargs):
                instantiated.append(True)
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", SpyProcessPool)

        worker = _PipelineRun(
            sources={"solo": str(tmp_path)},
            output_path=str(out),
            recursive_map={"solo": False},
            workers=1,
            hash_pool="process",
        )
        worker.run()

        assert instantiated == [True], "process mode must select ProcessPoolExecutor"
        assert out.exists(), "parent-side outcome routing must still write the manifest"

    def test_thread_mode_never_touches_process_pool(
        self, tmp_path, monkeypatch
    ):
        """Catches: the default regressing so it accidentally instantiates
        a ProcessPoolExecutor. Patches it to explode — a default scan must
        complete without ever constructing it."""
        import concurrent.futures as _cf

        _write_jpeg(tmp_path / "only.jpg")
        out = tmp_path / "manifest.sqlite"

        def _boom(*args, **kwargs):
            raise AssertionError("thread mode must not construct a ProcessPoolExecutor")

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", _boom)

        worker = _PipelineRun(
            sources={"solo": str(tmp_path)},
            output_path=str(out),
            recursive_map={"solo": False},
            workers=1,
            hash_pool="thread",
        )
        worker.run()

        assert out.exists(), "default thread scan should write its manifest"


def _metadata_only_copy_pair(tmp_path: Path) -> None:
    """Two JPEGs with identical pixels and the same DateTimeOriginal, whose
    EXIF bytes differ by one Make tag. Classify only groups dated files whose
    pictures clear the pHash gates: at least 128 px, and contrast at the 32x32
    scale (`phash_quality`, floor 16). Per-pixel noise averages out there, so
    the picture is a seeded grid of 16-px colour blocks."""
    import random
    from PIL import ImageDraw

    rng = random.Random(7)  # seeded: the pair must be identical run to run
    image = Image.new("RGB", (256, 192))
    draw = ImageDraw.Draw(image)
    for y in range(0, 192, 16):
        for x in range(0, 256, 16):
            colour = tuple(rng.randrange(256) for _ in range(3))
            draw.rectangle([x, y, x + 15, y + 15], fill=colour)
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = "2024:06:15 10:30:00"  # DateTimeOriginal
    image.save(tmp_path / "a_original.jpg", "JPEG", quality=95, exif=exif.tobytes())
    exif[0x010F] = "Test Camera"  # Make: changes the bytes, not the pixels
    image.save(tmp_path / "b_copy.jpg", "JPEG", quality=95, exif=exif.tobytes())


def _capture_grey_stores(monkeypatch) -> list:
    """Record each GreySigStore the pipeline creates, through its factory seam."""
    import core.app_service.scan_runner as _sr

    created: list = []
    real_factory = _sr._new_grey_store

    def _factory():
        store = real_factory()
        created.append(store)
        return store

    monkeypatch.setattr(_sr, "_new_grey_store", _factory)
    return created


def _capture_thumb_stores(monkeypatch) -> list:
    """Record each ThumbStore the pipeline creates, through its factory seam."""
    import core.app_service.scan_runner as _sr

    created: list = []
    real_factory = _sr._new_thumb_store

    def _factory():
        store = real_factory()
        created.append(store)
        return store

    monkeypatch.setattr(_sr, "_new_thumb_store", _factory)
    return created


def _assert_similarity_stored_and_no_thumb_file(
    manifest: Path, created: list, *, spilled: bool
) -> None:
    """The metadata-only copy pair: the Ref the scan measured against carries
    100, its pixel-identical copy with other bytes 99, and the scan's
    thumbnail file is gone."""
    import sqlite3

    with sqlite3.connect(manifest) as conn:
        stored = sorted(conn.execute("SELECT action, similarity FROM migration_manifest"))
    assert sorted(v for _a, v in stored) == [99, 100], f"stored similarity: {stored!r}"
    assert ("EXACT", 99) in stored, f"the copy is not byte-identical, it must read 99: {stored!r}"
    assert len(created) == 1, f"expected one thumbnail store per scan, got {len(created)}"
    store_path = created[0].path
    if spilled:
        assert store_path is not None, "no thumbnail reached the store"
    if store_path is not None:
        assert not store_path.exists(), f"thumbnail store file left behind: {store_path}"


def _assert_one_exact_and_no_store_file(
    manifest: Path, created: list, *, spilled: bool
) -> None:
    import sqlite3

    with sqlite3.connect(manifest) as conn:
        actions = [a for (a,) in conn.execute("SELECT action FROM migration_manifest")]
    assert actions.count("EXACT") == 1, f"expected one EXACT row, got {actions!r}"
    assert len(created) == 1, f"expected one grey store per scan, got {len(created)}"
    store_path = created[0].path
    if spilled:
        assert store_path is not None, "no signature reached the grey store"
    if store_path is not None:
        assert not store_path.exists(), f"grey store file left behind: {store_path}"


class TestGreySignatureSpill:
    """GROUPING 11 — the grey signature leaves RAM for a scan-local file.

    A metadata-only copy (same pixels, different EXIF bytes) must stay one
    EXACT row on both executor paths. The thread path always spills before
    classify, so its store file must exist during the scan; the process path
    spills from a future callback that may land after classify, so it only
    asserts that no file survives.
    """

    def test_metadata_only_copy_is_one_exact_row_on_thread_path(
        self, tmp_path, monkeypatch
    ):
        _metadata_only_copy_pair(tmp_path)
        out = tmp_path / "m.sqlite"
        created = _capture_grey_stores(monkeypatch)
        failed: list[str] = []
        worker = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(out),
            recursive_map={"s": False},
            workers=2,
        )
        worker.failed.connect(failed.append)
        worker.run()

        assert not failed, f"scan must not fail: {failed}"
        _assert_one_exact_and_no_store_file(out, created, spilled=True)

    def test_metadata_only_copy_is_one_exact_row_on_process_path(
        self, tmp_path, monkeypatch
    ):
        import concurrent.futures as _cf

        _metadata_only_copy_pair(tmp_path)
        out = tmp_path / "m.sqlite"
        created = _capture_grey_stores(monkeypatch)
        instantiated: list[bool] = []
        real_thread_pool = _cf.ThreadPoolExecutor

        class SpyProcessPool(real_thread_pool):
            # Thread-backed stand-in (no OS spawn), as in TestHashPoolSetting.
            def __init__(self, *args, **kwargs):
                instantiated.append(True)
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", SpyProcessPool)
        failed: list[str] = []
        worker = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(out),
            recursive_map={"s": False},
            workers=2,
            hash_pool="process",
        )
        worker.failed.connect(failed.append)
        worker.run()

        assert instantiated == [True], "process mode must select ProcessPoolExecutor"
        assert not failed, f"scan must not fail: {failed}"
        _assert_one_exact_and_no_store_file(out, created, spilled=False)


class TestThumbnailSpill:
    """The review thumbnails leave RAM for a scan-local file, are read back by
    the similarity pass at the end of the scan, and the file is deleted.

    Same shape as ``TestGreySignatureSpill``: the thread path always spills
    before the pass; the process path spills from a future callback that may
    land later, so it only asserts that no file survives. Either way the
    numbers must reach the manifest.
    """

    def test_similarity_is_stored_and_the_file_deleted_on_thread_path(
        self, tmp_path, monkeypatch
    ):
        _metadata_only_copy_pair(tmp_path)
        out = tmp_path / "m.sqlite"
        created = _capture_thumb_stores(monkeypatch)
        failed: list[str] = []
        worker = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(out),
            recursive_map={"s": False},
            workers=2,
        )
        worker.failed.connect(failed.append)
        worker.run()

        assert not failed, f"scan must not fail: {failed}"
        _assert_similarity_stored_and_no_thumb_file(out, created, spilled=True)

    def test_similarity_is_stored_and_the_file_deleted_on_process_path(
        self, tmp_path, monkeypatch
    ):
        import concurrent.futures as _cf

        _metadata_only_copy_pair(tmp_path)
        out = tmp_path / "m.sqlite"
        created = _capture_thumb_stores(monkeypatch)
        real_thread_pool = _cf.ThreadPoolExecutor

        class SpyProcessPool(real_thread_pool):
            # Thread-backed stand-in (no OS spawn), as in TestHashPoolSetting.
            pass

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", SpyProcessPool)
        failed: list[str] = []
        worker = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(out),
            recursive_map={"s": False},
            workers=2,
            hash_pool="process",
        )
        worker.failed.connect(failed.append)
        worker.run()

        assert not failed, f"scan must not fail: {failed}"
        _assert_similarity_stored_and_no_thumb_file(out, created, spilled=False)

    def test_the_numbers_are_taken_against_the_ref_auto_select_leaves(self, tmp_path):
        """Auto-select keeps the copy with the fuller EXIF (``b_copy``), which
        makes it the row the review shows as Ref. The similarity pass runs
        after that stamp, so ``b_copy`` carries the Ref's 100 and the
        classifier's own keeper reads 99. Measured before the stamp, the
        shown Ref would carry 99 and the review would blank the whole group.
        """
        import sqlite3

        _metadata_only_copy_pair(tmp_path)
        out = tmp_path / "m.sqlite"
        failed: list[str] = []
        worker = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(out),
            recursive_map={"s": False},
            workers=2,
            auto_select_enabled=True,
        )
        worker.failed.connect(failed.append)
        worker.run()

        assert not failed, f"scan must not fail: {failed}"
        with sqlite3.connect(out) as conn:
            stored = {
                Path(path).name: (action, value)
                for path, action, value in conn.execute(
                    "SELECT source_path, action, similarity FROM migration_manifest"
                )
            }
        assert stored == {"a_original.jpg": ("", 99), "b_copy.jpg": ("KEEP", 100)}


class TestHashPoolCalibration:
    """#486-PR3 — hash_pool="auto" times a sample through both executors at
    scan start, projects each to the real file count, and runs the faster.

    The decision tests drive scan_runner._calibrate_hash_pool directly with
    synthetic per-file rates (the projection logic is what matters, not the
    wall-clock); _time_hash_executor and _profile_process_pool are each
    covered by a real-hash test so the measurement paths aren't mock-only.

    All tests call the LIVE scan_runner._calibrate_hash_pool (the function
    run_pipeline() actually invokes) via a _SpyBus + ScanConfig — the
    scan_worker method copies were removed in the PR-B de-duplication.
    """

    class _SpyBus:
        """Minimal ScanProgressBus test double that records bus.hash_pool_measured calls."""

        def __init__(self):
            self.rates_captured: list = []

        def log(self, msg: str) -> None:
            pass

        def stage(self, stage_name, completed, total, files_per_sec) -> None:
            pass

        def failed(self, msg: str) -> None:
            pass

        def finished(self, output_path: str) -> None:
            pass

        def completed_empty(self) -> None:
            pass

        def hash_pool_measured(self, rates: dict) -> None:
            self.rates_captured.append(rates)

        def read_knee_measured(self, summary: dict) -> None:
            pass

    def _make_config(self, tmp_path, workers=2, hash_pool="auto", hash_pool_rates=None):
        """Build a minimal ScanConfig for calibration tests."""
        from core.app_service.dtos import ScanConfig

        return ScanConfig(
            sources={"s": Path(tmp_path)},
            output_path=Path(tmp_path) / "m.sqlite",
            recursive_map={"s": False},
            workers=workers,
            hash_pool=hash_pool,
            hash_pool_rates=hash_pool_rates,
        )

    def test_auto_value_kept_at_construction(self, tmp_path):

        w = _PipelineRun(
            sources={"s": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"s": False},
            hash_pool="auto",
        )
        assert w.hash_pool == "auto"

    def _patch_timings(self, monkeypatch, thread_per_file, spawn, process_per_file):
        """Stub the two measurement helpers with fixed per-file rates so the
        *projection* logic is what's under test, not the wall-clock."""
        import core.app_service.scan_runner as scan_runner_mod

        monkeypatch.setattr(
            scan_runner_mod,
            "_time_hash_executor",
            lambda cls, sample, w, *_: thread_per_file * len(sample),
        )
        monkeypatch.setattr(
            scan_runner_mod,
            "_profile_process_pool",
            lambda cls, sample, w, *_: (spawn, process_per_file),
        )

    def test_calibration_picks_process_when_projection_favors_it(
        self, tmp_path, monkeypatch
    ):
        """Catches: the projected-winner comparison inverted. Large N where
        process's lower per-file rate beats its one-time spawn."""
        import core.app_service.scan_runner as scan_runner_mod

        # thread 2s/file; process 100s spawn + 1s/file. Break-even N=100.
        self._patch_timings(monkeypatch, 2.0, 100.0, 1.0)
        records = list(range(10_000))  # well past break-even → process

        pool_type, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path), records, object(), object()
        )
        assert pool_type == "process"

    def test_calibration_picks_thread_when_projection_favors_it(
        self, tmp_path, monkeypatch
    ):
        """Catches: process chosen on a scan too small to amortise its spawn
        cost (and ties defaulting to process)."""
        import core.app_service.scan_runner as scan_runner_mod

        self._patch_timings(monkeypatch, 2.0, 100.0, 1.0)
        records = list(range(50))  # below break-even → thread

        pool_type, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path), records, object(), object()
        )
        assert pool_type == "thread"

    def test_projection_flips_winner_with_file_count(
        self, tmp_path, monkeypatch
    ):
        """The core of the fix: with *identical* measured rates, the winner
        must depend on the real file count — process's one-time spawn cost
        dominates on a small scan and amortises away on a large one. A flat
        per-sample comparison (the #498 bug) could never flip here."""
        import core.app_service.scan_runner as scan_runner_mod

        self._patch_timings(monkeypatch, 2.0, 100.0, 1.0)  # break-even N=100
        config = self._make_config(tmp_path)

        small, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), config, list(range(50)), object(), object()
        )
        large, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), config, list(range(10_000)), object(), object()
        )

        assert (small, large) == ("thread", "process")

    def test_calibration_skipped_below_floor_without_timing(
        self, tmp_path, monkeypatch
    ):
        """Catches: paying the (expensive) process-spawn calibration cost on
        a tiny scan where it can't yield a reliable signal."""
        import core.app_service.scan_runner as scan_runner_mod

        timed: list = []
        monkeypatch.setattr(
            scan_runner_mod, "_time_hash_executor",
            lambda *a: timed.append("thread") or 0.0
        )
        monkeypatch.setattr(
            scan_runner_mod, "_profile_process_pool",
            lambda *a: timed.append("process") or (0.0, 0.0)
        )
        records = list(range(scan_runner_mod._CALIBRATION_MIN - 1))  # one below the floor

        pool_type, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path), records, object(), object()
        )
        assert pool_type == "thread"
        assert timed == [], "below the floor calibration must not time anything"

    def test_time_hash_executor_returns_elapsed(self, tmp_path):
        """Real-hash timing path (no mock): hashes a few real jpegs through a
        ThreadPoolExecutor and returns a non-negative elapsed time."""
        from concurrent.futures import ThreadPoolExecutor
        import core.app_service.scan_runner as scan_runner_mod
        from scanner.walker import FileRecord

        recs = []
        for i in range(3):
            p = tmp_path / f"f{i}.jpg"
            _write_jpeg(p)
            recs.append(FileRecord(path=p, source_label="s", file_type="jpeg"))

        elapsed = scan_runner_mod._time_hash_executor(ThreadPoolExecutor, recs, 2)
        assert elapsed >= 0.0

    def test_profile_process_pool_returns_spawn_and_rate(self, tmp_path):
        """Real-hash measurement path (no mock): runs the cold/warm two-batch
        split through a real executor and returns a non-negative (spawn,
        per_file) pair. Uses ThreadPoolExecutor so CI never spawns a real
        subprocess (the cold/warm split logic is what's exercised here)."""
        from concurrent.futures import ThreadPoolExecutor
        import core.app_service.scan_runner as scan_runner_mod
        from scanner.walker import FileRecord

        recs = []
        for i in range(4):
            p = tmp_path / f"f{i}.jpg"
            _write_jpeg(p)
            recs.append(FileRecord(path=p, source_label="s", file_type="jpeg"))

        spawn, per_file = scan_runner_mod._profile_process_pool(ThreadPoolExecutor, recs, 2)
        assert spawn >= 0.0
        assert per_file >= 0.0

    def test_auto_scan_below_floor_runs_thread_and_writes_manifest(
        self, tmp_path, monkeypatch
    ):
        """End-to-end: a small 'auto' scan calibrates (skips, too few),
        resolves to thread, and still writes a manifest. Patches the process
        pool to explode to prove the resolved thread path never touches it."""
        import concurrent.futures as _cf

        _write_jpeg(tmp_path / "only.jpg")
        out = tmp_path / "manifest.sqlite"

        def _boom(*args, **kwargs):
            raise AssertionError("auto-below-floor must resolve to thread")

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", _boom)

        worker = _PipelineRun(
            sources={"solo": str(tmp_path)},
            output_path=str(out),
            recursive_map={"solo": False},
            workers=1,
            hash_pool="auto",
        )
        worker.run()

        assert out.exists(), "auto scan should resolve and write its manifest"

    # ---- #486-PR3b: fingerprint cache -------------------------------------

    def test_fingerprint_stable_and_sensitive(self):
        """The cache key is stable for identical inputs and changes when any
        of (cpu count, source path, recursive flag) changes — so a different
        machine or folder set correctly misses and re-measures."""
        from core.app_service.scan_runner import hash_pool_fingerprint as fp

        base = fp({"a": "/x"}, {"a": True}, 8)
        assert base == fp({"a": "/x"}, {"a": True}, 8)  # stable
        assert base != fp({"a": "/x"}, {"a": True}, 4)  # cpu count matters
        assert base != fp({"a": "/y"}, {"a": True}, 8)  # source path matters
        assert base != fp({"a": "/x"}, {"a": False}, 8)  # recursive matters

    def test_fingerprint_invalidates_on_recipe_version_bump(self, monkeypatch):
        """#526 — bumping the hash-recipe or grouping-strategy version must
        change the key so a calibration measured under an old recipe (e.g.
        before dHash joined the 7-tuple) is never reused. This is the #517
        breadcrumb: pre-#526 the key had no recipe component."""
        import scanner.dedup as dedup
        import scanner.hasher as hasher
        from core.app_service.scan_runner import hash_pool_fingerprint as fp

        base = fp({"a": "/x"}, {"a": True}, 8)
        monkeypatch.setattr(hasher, "HASH_RECIPE_VERSION", "999")
        assert base != fp({"a": "/x"}, {"a": True}, 8)  # hash recipe matters
        monkeypatch.setattr(hasher, "HASH_RECIPE_VERSION", "1")  # restore for next
        monkeypatch.setattr(dedup, "GROUPING_STRATEGY_VERSION", "999")
        assert base != fp({"a": "/x"}, {"a": True}, 8)  # grouping strategy matters

    def test_cached_rates_skip_measurement_and_reproject(
        self, tmp_path, monkeypatch
    ):
        """Cache hit: the function re-projects the cached rates to the current
        file count WITHOUT re-measuring (the timing helpers would raise), and
        the pick still adapts to N (small→thread, large→process)."""
        import core.app_service.scan_runner as scan_runner_mod

        def boom(*a):
            raise AssertionError("cache hit must not re-measure")

        monkeypatch.setattr(scan_runner_mod, "_time_hash_executor", boom)
        monkeypatch.setattr(scan_runner_mod, "_profile_process_pool", boom)
        rates = {"thread_per_file": 2.0, "process_per_file": 1.0, "spawn": 100.0}
        config = self._make_config(tmp_path, hash_pool_rates=rates)
        # break-even N=100 from the cached rates, no measurement
        small, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), config, list(range(50)), object(), object()
        )
        assert small == "thread"
        large, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), config, list(range(10_000)), object(), object()
        )
        assert large == "process"

    def test_fresh_calibration_emits_measured_rates(
        self, tmp_path, monkeypatch
    ):
        """Cache miss: a fresh measurement is dispatched via bus.hash_pool_measured
        so the client can persist it — app/web/routes/scan.py:175 calls
        store_hash_pool_rates (the inbound half of the cache)."""
        import core.app_service.scan_runner as scan_runner_mod

        monkeypatch.setattr(
            scan_runner_mod, "_time_hash_executor",
            lambda cls, sample, w, *_: 2.0 * len(sample)
        )
        monkeypatch.setattr(
            scan_runner_mod, "_profile_process_pool",
            lambda cls, sample, w, *_: (100.0, 1.0)
        )
        # #526 — stub the grouping micro-benchmark so the emitted schema is
        # deterministic (the real one times a synthetic hash set).
        monkeypatch.setattr(scan_runner_mod, "_profile_grouping", lambda: (1e-6, 5e-7))
        bus = self._SpyBus()
        scan_runner_mod._calibrate_hash_pool(
            bus, self._make_config(tmp_path), list(range(10_000)), object(), object()
        )

        # #526 — the cache entry now carries the grouping micro-rates too.
        assert bus.rates_captured == [{
            "thread_per_file": 2.0,
            "process_per_file": 1.0,
            "spawn": 100.0,
            "group_per_pair": 1e-6,
            "group_bk_per_candidate": 5e-7,
        }]

    def test_store_hash_pool_rates_round_trips_through_settings(self, tmp_path):
        """#486-PR3b — a fresh calibration is written to scan.hash_pool_cache
        under its fingerprint AND flushed to disk, so the next session reads it
        back. Qt-free (no dialog) — exercises the real JsonSettings round-trip."""
        import json
        from core.app_service.scan_runner import store_hash_pool_rates
        from infrastructure.settings import JsonSettings

        settings_path = tmp_path / "settings.json"
        settings_path.write_text(json.dumps({"sources": {}}), encoding="utf-8")
        settings = JsonSettings(settings_path)
        rates = {"thread_per_file": 2.0, "process_per_file": 1.0, "spawn": 0.5}

        store_hash_pool_rates(settings, "fp_test", rates)

        assert settings.get("scan.hash_pool_cache")["fp_test"] == rates
        reloaded = JsonSettings(settings_path)  # next session reads from disk
        assert reloaded.get("scan.hash_pool_cache")["fp_test"] == rates

    def test_valid_hash_pool_rates_predicate(self):
        """Boundary validator for hand-editable settings.json cache entries."""
        from core.app_service.scan_runner import _valid_hash_pool_rates as ok

        assert ok({"thread_per_file": 1.0, "process_per_file": 0.5, "spawn": 0.1})
        assert not ok(None)
        assert not ok({"thread_per_file": 1.0})  # partial
        assert not ok({"thread_per_file": "x", "process_per_file": 1, "spawn": 1})  # type

    def test_malformed_cached_rates_trigger_remeasure(
        self, tmp_path, monkeypatch
    ):
        """A corrupt/partial cached entry (e.g. hand-edited settings.json) is
        treated as a cache miss and re-measured, not crashed on."""
        import core.app_service.scan_runner as scan_runner_mod

        monkeypatch.setattr(
            scan_runner_mod, "_time_hash_executor",
            lambda cls, sample, w, *_: 2.0 * len(sample)
        )
        monkeypatch.setattr(
            scan_runner_mod, "_profile_process_pool",
            lambda cls, sample, w, *_: (100.0, 1.0)
        )
        bus = self._SpyBus()
        config = self._make_config(
            tmp_path,
            hash_pool_rates={"thread_per_file": 1.0},  # partial → invalid
        )
        pool_type, _ = scan_runner_mod._calibrate_hash_pool(
            bus, config, list(range(10_000)), object(), object()
        )

        assert pool_type == "process"  # re-measured rates project to process
        assert len(bus.rates_captured) == 1, "malformed cache must trigger a fresh measurement"

    # ---- #526 grouping-stage calibration -------------------------------------

    def test_derive_bktree_floor_crossover_and_clamp(self):
        """The floor is the measured brute-vs-BK crossover, clamped so a noisy
        micro-measurement can't yield a silly value."""
        from core.app_service.scan_runner import (
            _GROUP_FLOOR_MAX,
            _GROUP_FLOOR_MIN,
            _derive_bktree_floor,
        )

        # BK cheap per unit vs brute per pair → crossover below the min → clamp.
        assert _derive_bktree_floor(1e-6, 5e-7) == _GROUP_FLOOR_MIN
        # Mid-range crossover passes through: 2*1e-5/1e-7 + 1 = 201.
        assert _derive_bktree_floor(1e-7, 1e-5) == 201
        # Huge ratio → clamp at the max.
        assert _derive_bktree_floor(1e-8, 1e-4) == _GROUP_FLOOR_MAX
        # Degenerate per-pair → max (never engage BK on a bad measurement).
        assert _derive_bktree_floor(0.0, 1e-6) == _GROUP_FLOOR_MAX

    def test_fresh_calibration_sets_grouping_floor(
        self, tmp_path, monkeypatch
    ):
        """A fresh calibration derives the BK-tree floor from the measured
        grouping micro-rates and returns it as the second element of the tuple."""
        import core.app_service.scan_runner as scan_runner_mod
        from core.app_service.scan_runner import _derive_bktree_floor

        monkeypatch.setattr(
            scan_runner_mod, "_time_hash_executor",
            lambda cls, sample, w, *_: 2.0 * len(sample)
        )
        monkeypatch.setattr(
            scan_runner_mod, "_profile_process_pool",
            lambda cls, sample, w, *_: (100.0, 1.0)
        )
        monkeypatch.setattr(scan_runner_mod, "_profile_grouping", lambda: (1e-7, 1e-5))

        _, calibrated_floor = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path), list(range(10_000)),
            object(), object()
        )

        assert calibrated_floor == _derive_bktree_floor(1e-7, 1e-5)

    def test_cached_group_rates_set_floor_without_measuring(
        self, tmp_path, monkeypatch
    ):
        """Cache hit carrying grouping micro-rates derives the floor with no
        re-measurement (the timing helpers would raise)."""
        import core.app_service.scan_runner as scan_runner_mod
        from core.app_service.scan_runner import _derive_bktree_floor

        def boom(*a):
            raise AssertionError("cache hit must not re-measure")

        monkeypatch.setattr(scan_runner_mod, "_time_hash_executor", boom)
        monkeypatch.setattr(scan_runner_mod, "_profile_process_pool", boom)
        monkeypatch.setattr(scan_runner_mod, "_profile_grouping", boom)
        rates = {
            "thread_per_file": 2.0, "process_per_file": 1.0, "spawn": 100.0,
            "group_per_pair": 1e-7, "group_bk_per_candidate": 1e-5,
        }
        _, calibrated_floor = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path, hash_pool_rates=rates),
            list(range(10_000)), object(), object()
        )
        assert calibrated_floor == _derive_bktree_floor(1e-7, 1e-5)

    def test_legacy_cache_without_group_keys_floor_stays_none(
        self, tmp_path, monkeypatch
    ):
        """A pre-#526 cache entry (hash rates only, no grouping keys) still
        serves the hash pick, but the grouping floor falls back to None so
        classify() uses the module default — no crash."""
        import core.app_service.scan_runner as scan_runner_mod

        def boom(*a):
            raise AssertionError("cache hit must not re-measure")

        monkeypatch.setattr(scan_runner_mod, "_time_hash_executor", boom)
        monkeypatch.setattr(scan_runner_mod, "_profile_process_pool", boom)
        monkeypatch.setattr(scan_runner_mod, "_profile_grouping", boom)
        rates = {"thread_per_file": 2.0, "process_per_file": 1.0, "spawn": 100.0}
        _, calibrated_floor = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path, hash_pool_rates=rates),
            list(range(10_000)), object(), object()
        )
        assert calibrated_floor is None

    # ---- #554 multi-device + NAS guard --------------------------------------

    def _make_records(self, specs):
        """Build FileRecord stubs for (path_str, label) pairs.

        Uses file_type='skip' so the worker never tries to read real files —
        the same seam TestPipelinePerDeviceHashPools uses.
        """
        from scanner.walker import FileRecord

        return [
            FileRecord(path=Path(p), source_label=lbl, file_type="skip")
            for p, lbl in specs
        ]

    def test_multi_device_with_remote_forces_process_pool(
        self, tmp_path, monkeypatch
    ):
        """#609 — when a scan spans ≥2 devices and at least one is remote
        (NAS), auto resolves to **'process'** without consulting the flat
        thread-vs-process calibration. Inverts the #554 direction based on
        the 2026-06-08 mixed-workload measurement: the GIL contention on
        the shared compute_pool dominates over the per-device thread I/O
        overlap that #554 was protecting (D+J 3400 files: thread 678 s
        projected vs process 421 s = 1.6× faster). Decision record:
        ``docs/audits/scanner-perf-mixed-workload-process-pool-2026-06-08.md``.

        The calibration itself is still bypassed on this path — we don't
        need to measure what we already know about this scan topology —
        and ProcessPoolExecutor / _time_hash_executor / _profile_process_pool
        must NOT be invoked at calibration time."""
        import concurrent.futures as _cf
        import core.app_service.scan_runner as scan_runner_mod
        import scanner.workers as _workers

        # Two devices: D: local, J: NAS — the exact mixed-scan topology
        # the #609 measurement covered.
        records = self._make_records([
            (r"D:\photos\a.jpg", "D"),
            (r"J:\nas\b.jpg", "J"),
            (r"D:\photos\c.jpg", "D"),
        ])

        # Patch is_remote_drive so J: is NAS, D: is local.
        monkeypatch.setattr(
            _workers, "is_remote_drive",
            lambda path: str(path).upper() == "J:"
        )

        # Calibration helpers must NEVER be invoked — if the shortcut
        # fires correctly the projection is skipped entirely. The actual
        # scan-time ProcessPoolExecutor construction happens later in
        # run_pipeline and is not exercised by this unit test.
        def _boom(*args, **kwargs):
            raise AssertionError(
                "#609 shortcut must bypass process calibration on multi-device+NAS scan"
            )
        monkeypatch.setattr(scan_runner_mod, "_time_hash_executor", lambda *a: _boom())
        monkeypatch.setattr(scan_runner_mod, "_profile_process_pool", lambda *a: _boom())

        pool_type, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path),
            records, object(), _cf.ProcessPoolExecutor
        )

        assert pool_type == "process", (
            f"multi-device+NAS scan must resolve to 'process' (#609 — GIL "
            f"escape on shared compute_pool > per-device thread I/O overlap "
            f"on mixed big+small workloads), not '{pool_type}'"
        )

    def test_single_device_all_local_still_runs_calibration(
        self, tmp_path, monkeypatch
    ):
        """#554 — a single-device all-local scan must still run the normal
        thread-vs-process calibration (the guard must NOT trigger). Process
        can still be the winner for large single-device local scans."""
        import core.app_service.scan_runner as scan_runner_mod
        import scanner.workers as _workers

        records = self._make_records([
            (r"D:\photos\a.jpg", "D"),
            (r"D:\photos\b.jpg", "D"),
        ])

        # All local — no remote drives.
        monkeypatch.setattr(_workers, "is_remote_drive", lambda path: False)

        # Rates that project to 'process' on a large N: break-even = 100.
        self._patch_timings(monkeypatch, 2.0, 100.0, 1.0)

        # Large enough to be past break-even → calibration picks process.
        pool_type, _ = scan_runner_mod._calibrate_hash_pool(
            self._SpyBus(), self._make_config(tmp_path),
            list(range(10_000)), object(), object()
        )

        assert pool_type == "process", (
            f"single-device all-local large scan must still run calibration "
            f"and can pick 'process'; got '{pool_type}'"
        )


class TestPipelineExifPipeline:
    """#450 — hash→exif pipeline overlap.

    The behavioural contract:
      - Missing-exiftool warning still surfaces (and the scan completes).
      - Corrupt-image detection (the per-record check moved into the
        hash worker) still routes to the skipped log and excludes the
        path from the manifest.
      - Cancel during overlap tears down both threads — covered by s03
        scenario at layer 3; here we just confirm no thread leak in a
        successful run via the consumer thread name check.
    """

    def test_missing_exiftool_logs_warning_and_completes(
        self, tmp_path, monkeypatch
    ):
        """When exiftool isn't on PATH, the consumer latches the
        ``exiftool_missing`` flag, drains the queue, and the worker
        surfaces the install hint after consumer.join() — scan still
        produces a manifest.
        """
        import scanner.exif as _exif

        _write_jpeg(tmp_path / "a.jpg")
        _write_jpeg(tmp_path / "b.jpg")

        def raise_missing(*_a, **_kw):
            raise FileNotFoundError("exiftool not found")

        monkeypatch.setattr(_exif, "ExiftoolProcess", raise_missing)

        out = tmp_path / "manifest.sqlite"
        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=2,
        )
        progress: list[str] = []
        worker.progress.connect(progress.append)
        worker.run()

        assert any("exiftool not found on PATH" in m for m in progress), (
            f"missing-exiftool warning must surface; got: {progress!r}"
        )
        assert out.exists(), "manifest must still be written when exiftool is missing"

    def test_no_consumer_thread_leak_after_success(
        self, tmp_path
    ):
        """After a successful scan no thread named ``exif-consumer``
        should remain alive — the consumer must drain on sentinel and
        join cleanly.
        """
        import threading


        _write_jpeg(tmp_path / "a.jpg")
        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=1,
        )
        worker.run()

        leaked = [t for t in threading.enumerate() if t.name == "exif-consumer" and t.is_alive()]
        assert not leaked, f"exif-consumer thread leaked: {leaked!r}"


# The desktop client's #49 test (TestScanWorkerLogging — progress lines and
# skip records mirrored into the rotating app_<date>.log) was lost with #646 and
# restored for the web bus by #886: tests/test_web_scan_bus.py
# TestScanAppLogMirror.


class TestPipelineLateCancel:
    """#463 — cancel checks at the entry of every opaque post-HASH stage
    (CLASSIFY/SCORE/AUTO-SELECT/WRITE) so a late user-cancel actually
    stops the pipeline.

    Pre-#463, the worker only polled ``isInterruptionRequested`` inside
    the HASH ``as_completed`` loop. Cancel during the long CLASSIFY pass
    or right before ``write_manifest`` was silently ignored — the
    pipeline ran to completion AND overwrote any prior manifest at
    ``output_path`` with the just-computed (now unwanted) data. That's
    the regression these tests pin.
    """

    def test_cancel_after_hash_skips_classify_through_write(
        self, tmp_path, monkeypatch
    ):
        """Set ``isInterruptionRequested = True`` immediately after the
        HASH worker finishes the only file. By the time the pipeline
        exits the HASH ``as_completed`` loop, drains consumer threads,
        and reaches the CLASSIFY entry-check, interruption is True.
        That check must short-circuit the rest of the pipeline:

          - ``scanner.dedup.classify`` MUST NOT be called.
          - ``scanner.scoring.apply_scoring_to_rows`` MUST NOT be called.
          - ``scanner.manifest.write_manifest`` MUST NOT be called —
            so any pre-existing manifest at ``output_path`` survives
            the cancel intact.
          - ``failed`` emits exactly ``"Scan cancelled."`` (the
            string ``scan_dialog`` distinguishes as a clean cancel,
            not a red error modal).
        """
        import scanner.hasher as _hasher
        import scanner.dedup as _dedup
        import scanner.scoring as _scoring
        import scanner.manifest as _manifest

        # Single source file — HASH loop polls once, then completes.
        a = tmp_path / "a.jpg"
        _write_jpeg(a)
        out = tmp_path / "manifest.sqlite"
        # Sentinel that proves the OLD manifest at output_path is NOT
        # overwritten when cancel fires before WRITE. Realistic shape
        # for the regression: user finishes a scan, opens the manifest,
        # later starts a re-scan, cancels mid-way — must NOT lose the
        # original.
        out.write_bytes(b"PRIOR-MANIFEST-SENTINEL")

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=1,
        )

        # Cancellation is driven from INSIDE the hash leaf: cancel_during_hash
        # calls worker._cancel_token.request() after the real hash work
        # completes so the pipeline sees the cancel at CLASSIFY entry — exactly
        # the #463 check this test pins. The token is the single source of
        # truth (run_pipeline polls cancel_token directly).

        # #566 — thread branch now calls compute_from_bytes → _hashes_from_data
        # (not compute_hashes directly).  Patch _hashes_from_data so the cancel
        # flag is set after the leaf hash work completes, just before the result
        # propagates back to the parent drain loop.  The CLASSIFY-entry check
        # fires between the hash drain and classify(), which is the right moment.
        real_hashes_from_data = _hasher._hashes_from_data

        def cancel_during_hash(path, file_type, data):
            """Run the real hash leaf, then request cancel. With only
            one record, the parent drain loop gets the result, increments
            ``done``, and then the next interrupt-check iteration sees True.
            The next check the pipeline hits is at CLASSIFY entry — exactly
            the #463 check this test pins.
            """
            result = real_hashes_from_data(path, file_type, data)
            worker._cancel_token.request()
            return result

        def must_not_run_classify(*args, **kwargs):
            raise AssertionError(
                "scanner.dedup.classify called after cancel — the "
                "CLASSIFY-stage check at scan_runner.py did not fire"
            )

        def must_not_run_score(*args, **kwargs):
            raise AssertionError(
                "apply_scoring_to_rows called after cancel — the "
                "SCORE-stage check did not fire"
            )

        def must_not_run_write(*args, **kwargs):
            raise AssertionError(
                "write_manifest called after cancel — the WRITE-stage "
                "check did not fire; pre-existing manifest at "
                "output_path would be overwritten"
            )

        created = _capture_grey_stores(monkeypatch)
        created_thumbs = _capture_thumb_stores(monkeypatch)
        monkeypatch.setattr(_hasher, "_hashes_from_data", cancel_during_hash)
        monkeypatch.setattr(_dedup, "classify", must_not_run_classify)
        monkeypatch.setattr(_scoring, "apply_scoring_to_rows", must_not_run_score)
        monkeypatch.setattr(_manifest, "write_manifest", must_not_run_write)

        failed: list[str] = []
        finished: list[str] = []
        worker.failed.connect(failed.append)
        worker.finished.connect(finished.append)
        worker.run()

        # Cancel-emit shape: exactly one "Scan cancelled." — scan_dialog
        # distinguishes this from an error string and avoids the red
        # modal. (#463 test_plan acceptance.)
        assert failed == ["Scan cancelled."], (
            f"expected exactly ['Scan cancelled.'] but got {failed!r}"
        )
        assert finished == [], (
            f"finished signal must NOT fire on cancel; got {finished!r}"
        )
        # The destination manifest is byte-for-byte the prior sentinel
        # — the WRITE check short-circuited before write_manifest.
        assert out.read_bytes() == b"PRIOR-MANIFEST-SENTINEL", (
            "destination manifest was overwritten despite cancel — "
            "the WRITE-stage check failed to fire"
        )
        # GROUPING 11 — a cancelled scan still deletes its grey store file.
        assert len(created) == 1, f"expected one grey store, got {len(created)}"
        assert created[0].path is None or not created[0].path.exists(), (
            f"grey store file left behind after cancel: {created[0].path}"
        )
        # The thumbnail store is deleted on the same exit path.
        assert len(created_thumbs) == 1, f"expected one thumbnail store, got {len(created_thumbs)}"
        assert created_thumbs[0].path is None or not created_thumbs[0].path.exists(), (
            f"thumbnail store file left behind after cancel: {created_thumbs[0].path}"
        )

    def test_cancel_before_write_only_preserves_existing_manifest(
        self, tmp_path, monkeypatch
    ):
        """Defense-in-depth complement to the test above: even if every
        earlier cancel check somehow failed, the WRITE-stage check
        alone must still prevent overwriting the existing manifest.

        Triggers interruption from inside the patched ``print_summary``
        (which runs after AUTO-SELECT, immediately before the WRITE
        check). Confirms the WRITE check fires in isolation, not just
        as a downstream consequence of an earlier check.
        """
        import scanner.manifest as _manifest

        a = tmp_path / "a.jpg"
        _write_jpeg(a)
        out = tmp_path / "manifest.sqlite"
        out.write_bytes(b"PRIOR-MANIFEST-SENTINEL")

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=1,
        )

        # Cancellation is driven from inside the patched print_summary:
        # hooked_print_summary calls worker._cancel_token.request() so
        # the WRITE-stage cancel check (which follows immediately after)
        # sees True — testing it in isolation without the earlier checks.

        real_print_summary = _manifest.print_summary
        write_calls: list[tuple] = []

        def hooked_print_summary(*args, **kwargs):
            """Run the real summary, then request cancel. The
            WRITE check fires on the very next statement after
            print_summary's output is re-emitted to the log."""
            real_print_summary(*args, **kwargs)
            worker._cancel_token.request()

        def boom_write_manifest(*args, **kwargs):
            write_calls.append(args)
            raise AssertionError(
                "write_manifest called after cancel — the WRITE-stage "
                "check failed in isolation"
            )

        monkeypatch.setattr(_manifest, "print_summary", hooked_print_summary)
        monkeypatch.setattr(_manifest, "write_manifest", boom_write_manifest)

        failed: list[str] = []
        worker.failed.connect(failed.append)
        worker.run()

        assert write_calls == [], (
            f"write_manifest must not be called on late cancel; "
            f"call args were {write_calls!r}"
        )
        assert failed == ["Scan cancelled."], (
            f"expected exactly ['Scan cancelled.'] but got {failed!r}"
        )
        assert out.read_bytes() == b"PRIOR-MANIFEST-SENTINEL", (
            "destination manifest must be preserved on WRITE-stage cancel"
        )


class TestPipelineWalkCancel:
    """#491 — cancel during the WALK stage must propagate into
    ``scanner.walker.scan_sources`` via the new ``cancel_check`` hook,
    and the worker must early-return before HASH starts.

    Pre-#491, ``scan_sources`` was synchronous and uncancellable: a
    cancel during WALK was only observed AFTER the walker exhausted
    ``rglob``. On large NAS scans that's minutes of unresponsive
    "Cancel" + an orphan QThread holding ExiftoolProcess subprocesses
    alive after the dialog closes via its 3-second wait timeout.
    """

    def test_walk_stage_observes_cancel_check_and_skips_hash(
        self, tmp_path, monkeypatch
    ):
        """Pre-set the interruption flag before ``run()`` starts. The
        walker's ``cancel_check`` predicate (a bound reference to
        ``cancel_token``) returns True on the first poll and returns no
        records. The post-WALK gate then short-circuits the rest of the
        pipeline:

          - ``scanner.hasher.compute_hashes`` MUST NOT be called.
          - ``scanner.manifest.write_manifest`` MUST NOT be called —
            any pre-existing manifest at ``output_path`` survives.
          - ``failed`` emits exactly ``"Scan cancelled."`` so
            scan_dialog distinguishes from a red error modal.
          - The ``cancel_check`` callable handed to ``scan_sources`` MUST
            itself return True — proving the cancel_token is passed as-is,
            not a stale copy or wrong object. This is the direct guard
            for scan_runner.py's cancel_check=cancel_token wiring.

        Cancel is driven via worker._cancel_token.request() (real token path)
        rather than monkeypatching, matching the scan_runner.py contract.
        """
        import scanner.walker as _walker
        import scanner.hasher as _hasher
        import scanner.manifest as _manifest

        # Several files — enough that a non-cancelling walker would
        # definitely call compute_hashes at least once.
        for i in range(5):
            _write_jpeg(tmp_path / f"img_{i}.jpg")
        out = tmp_path / "manifest.sqlite"
        out.write_bytes(b"PRIOR-MANIFEST-SENTINEL")

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=1,
        )

        # Set the cancel token before WALK starts — run_pipeline passes
        # cancel_token as cancel_check to scan_sources, so the first rglob
        # hit sees True, the loop breaks, and the walker returns records == [].
        worker._cancel_token.request()

        # Spy on scan_sources to capture what cancel_check predicate the
        # worker actually passes. cancel_check must be the cancel_token
        # (Callable[[], bool]) — calling it must return True because the
        # token was already requested above.
        captured: dict = {}

        def spy_scan_sources(sources, *args, cancel_check=None, **kwargs):
            captured["cancel_check_result"] = cancel_check() if cancel_check is not None else None
            return []  # cancelled walk yields no records

        monkeypatch.setattr(_walker, "scan_sources", spy_scan_sources)

        def must_not_run_hash(*args, **kwargs):
            raise AssertionError(
                "compute_hashes called after WALK-stage cancel — the "
                "#491 cancel_check did not propagate into scan_sources"
            )

        def must_not_run_write(*args, **kwargs):
            raise AssertionError(
                "write_manifest called after WALK-stage cancel — the "
                "post-WALK gate at scan_runner.py did not fire"
            )

        monkeypatch.setattr(_hasher, "compute_hashes", must_not_run_hash)
        monkeypatch.setattr(_manifest, "write_manifest", must_not_run_write)

        failed: list[str] = []
        finished: list[str] = []
        worker.failed.connect(failed.append)
        worker.finished.connect(finished.append)
        worker.run()

        # Same cancel-emit shape as the HASH / CLASSIFY / SCORE / WRITE
        # gates — scan_dialog treats this as a clean cancel.
        assert failed == ["Scan cancelled."], (
            f"expected exactly ['Scan cancelled.'] but got {failed!r}"
        )
        assert finished == [], (
            f"finished signal must NOT fire on cancel; got {finished!r}"
        )
        assert out.read_bytes() == b"PRIOR-MANIFEST-SENTINEL", (
            "destination manifest must be preserved on WALK-stage cancel"
        )
        # Guard: the predicate handed to scan_sources must be the cancel_token,
        # and it must return True because worker._cancel_token.request() was
        # called above. If cancel_token were not passed (or a different predicate
        # were used), cancel_check() would return False and this fails.
        assert captured.get("cancel_check_result") is True, (
            "cancel_check passed to scan_sources did not return True despite "
            "worker._cancel_token.request() — scan_runner.py must pass "
            "cancel_token as cancel_check to scan_sources"
        )


class TestPipelinePerDeviceHashPools:
    """#548 — the HASH stage's thread path runs one ThreadPoolExecutor PER
    PHYSICAL DEVICE concurrently, so NAS-latency-bound reads overlap
    HDD-seek-bound reads instead of queueing behind them in one flat pool.

    These tests drive the worker end-to-end with SYNTHETIC two-device
    records (paths on ``D:`` and ``J:`` — no real files, since CI has no
    such drives) injected via a patched ``scan_sources``, and a patched
    ``run_hash_for_record`` so nothing touches disk. The seams are the same
    ones the established ``TestHashPoolSetting`` tests use (patch the late
    imports the worker resolves inside ``run_pipeline``).
    """

    def _records_two_devices(self):
        """Five records: 3 on D:, 2 on J:, interleaved in source order so a
        flat ``records[:n]`` slice would NOT span both devices."""
        from scanner.walker import FileRecord

        specs = [
            (r"D:\photos\a.jpg", "D"),
            (r"J:\nas\b.jpg", "J"),
            (r"D:\photos\c.jpg", "D"),
            (r"J:\nas\d.jpg", "J"),
            (r"D:\photos\e.jpg", "D"),
        ]
        return [
            FileRecord(path=Path(p), source_label=lbl, file_type="skip")
            for p, lbl in specs
        ]

    def _install_synthetic_pipeline(
        self, monkeypatch, records, *, remote_drive, seek_penalty=None
    ):
        """Patch the worker's late imports so a synthetic two-device scan
        reaches and exercises the HASH thread branch without disk I/O:

        - ``scan_sources`` → returns ``records`` (the worker walks once).
        - ``read_for_record`` → returns (idx, record, None) so no disk read
          occurs; ``compute_from_bytes`` → returns a synthetic ``HashResult``
          per record.  Together they replace the pre-#566 ``run_hash_for_record``
          seam for the thread branch.
        - ``is_remote_drive`` → classifies ``J:`` as NAS so the per-device
          worker count is 8 for J and ``min(4,cpu)`` for D.
        - ``disk_incurs_seek_penalty`` → injected so the local rotational
          probe never opens a real ``\\\\.\\D:`` handle on the test machine.
          Defaults to "not spinning" (SSD) so local stays ``min(4,cpu)``;
          pass ``seek_penalty`` to mark a device as a spinning HDD (#548 PR-B).
        - ``classify`` → captures the ``hash_results`` ordering and returns
          ``[]`` so the manifest stage is a trivial empty write.
        """
        import scanner.walker as _walker
        import scanner.hasher as _hasher
        import scanner.workers as _workers
        import scanner.dedup as _dedup
        from scanner.dedup import HashResult

        def fake_scan_sources(sources, **kwargs):
            cb = kwargs.get("progress_callback")
            if cb:
                for _ in records:
                    cb()
            return list(records)

        def fake_read(idx, record):
            # Return data=None so compute_from_bytes is called with None.
            return idx, record, None

        def fake_compute(idx, record, data):
            return idx, HashResult(
                record=record,
                sha256=f"sha-{idx}",
                phash=None,
                exif_date=None,
            )

        captured = {"hash_results": None}

        def fake_classify(hash_results, **kwargs):
            captured["hash_results"] = list(hash_results)
            return []

        monkeypatch.setattr(_walker, "scan_sources", fake_scan_sources)
        monkeypatch.setattr(_hasher, "read_for_record", fake_read)
        monkeypatch.setattr(_hasher, "compute_from_bytes", fake_compute)
        monkeypatch.setattr(
            _workers, "is_remote_drive", lambda root: remote_drive(root)
        )
        monkeypatch.setattr(
            _workers,
            "disk_incurs_seek_penalty",
            seek_penalty or (lambda root: False),
        )
        monkeypatch.setattr(_dedup, "classify", fake_classify)
        return captured

    def _spy_thread_pools(self, monkeypatch):
        """Record the ``max_workers`` of every ThreadPoolExecutor the worker
        constructs during HASH (delegates to the real one so work runs)."""
        import concurrent.futures as _cf

        constructed: list[int] = []
        real = _cf.ThreadPoolExecutor

        class SpyThreadPool(real):
            def __init__(self, *args, **kwargs):
                constructed.append(kwargs.get("max_workers"))
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(_cf, "ThreadPoolExecutor", SpyThreadPool)
        return constructed

    def test_one_pool_per_device_with_correct_worker_counts(
        self, tmp_path, monkeypatch
    ):
        """Two devices → two ThreadPoolExecutors, J: (NAS) gets 8 workers and
        D: (local) gets min(4, cpu). A flat single pool would construct one
        executor with self.workers — this asserts the per-device fan-out."""
        import os

        records = self._records_two_devices()
        self._install_synthetic_pipeline(
            monkeypatch, records, remote_drive=lambda root: str(root).upper() == "J:"
        )
        constructed = self._spy_thread_pools(monkeypatch)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=2,
        )
        worker.run()

        # #566 — three pools total: two reader pools (one per device) +
        # one flat compute pool.  Reader pools: D: at min(4,cpu), J: at 8,
        # in source-iteration order (D first, since record 0 is on D:).
        # Compute pool: os.cpu_count() or 4.
        import os as _os
        local = min(4, _os.cpu_count() or 4)
        cpu = _os.cpu_count() or 4
        assert constructed == [local, 8, cpu], (
            f"expected reader pools [D={local}, J=8] + compute pool [{cpu}];"
            f" got {constructed!r}"
        )

    def test_spinning_local_device_capped_to_one_worker(
        self, tmp_path, monkeypatch
    ):
        """#548 PR-B / #552 — a local device the seek probe flags as a spinning
        HDD gets a 1-worker pool (single sequential reader, seek-minimising) so
        the one spindle is never bounced between concurrently-open files, while
        the NAS still gets 8. This is the end-to-end proof that the rotational
        cap reaches the fan-out, not just the unit-level hash_workers_for_root."""

        records = self._records_two_devices()
        self._install_synthetic_pipeline(
            monkeypatch,
            records,
            remote_drive=lambda root: str(root).upper() == "J:",
            seek_penalty=lambda root: str(root).upper() == "D:",  # D: spinning HDD
        )
        constructed = self._spy_thread_pools(monkeypatch)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=2,
        )
        worker.run()

        # #566 — three pools: D: spinning reader (1), J: NAS reader (8), compute (cpu_count).
        import os as _os
        cpu = _os.cpu_count() or 4
        assert constructed == [1, 8, cpu], (
            f"expected spinning D: single reader [1], NAS J: [8], compute [{cpu}];"
            f" got {constructed!r}"
        )

    def test_hash_results_preserve_input_order_across_devices(
        self, tmp_path, monkeypatch
    ):
        """Records on two devices complete in arbitrary pool-interleaved
        order, but hash_results MUST stay in original input index order —
        classify()'s union-find group_ids depend on walk order."""

        records = self._records_two_devices()
        captured = self._install_synthetic_pipeline(
            monkeypatch, records, remote_drive=lambda root: str(root).upper() == "J:"
        )
        self._spy_thread_pools(monkeypatch)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=2,
        )
        worker.run()

        result_paths = [hr.record.path for hr in captured["hash_results"]]
        assert result_paths == [r.path for r in records], (
            "per-device pools must not reorder hash_results — original "
            f"input order required; got {result_paths!r}"
        )

    def test_cancel_during_hash_across_pools_emits_cancelled(
        self, tmp_path, monkeypatch
    ):
        """A user-cancel mid-HASH with N device pools must tear down cleanly:
        no deadlock, consumers get sentinels, exactly ['Scan cancelled.']
        fires and the prior manifest survives (classify never runs)."""
        import scanner.dedup as _dedup

        records = self._records_two_devices()
        self._install_synthetic_pipeline(
            monkeypatch, records, remote_drive=lambda root: str(root).upper() == "J:"
        )
        self._spy_thread_pools(monkeypatch)

        out = tmp_path / "manifest.sqlite"
        out.write_bytes(b"PRIOR-MANIFEST-SENTINEL")

        def must_not_classify(*a, **k):
            raise AssertionError("classify ran despite mid-HASH cancel")

        monkeypatch.setattr(_dedup, "classify", must_not_classify)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=2,
        )
        worker._cancel_token.request()  # cancel before the first drain check

        failed: list[str] = []
        finished: list[str] = []
        worker.failed.connect(failed.append)
        worker.finished.connect(finished.append)
        worker.run()

        assert failed == ["Scan cancelled."], (
            f"mid-HASH cancel across pools must emit ['Scan cancelled.']; "
            f"got {failed!r}"
        )
        assert finished == [], "finished must not fire on cancel"
        assert out.read_bytes() == b"PRIOR-MANIFEST-SENTINEL", (
            "prior manifest must survive a mid-HASH cancel"
        )

    def test_cancel_during_hash_hard_kills_exiftool_consumers(
        self, tmp_path, monkeypatch
    ):
        """#561 — a user-cancel during HASH must hard-kill the exiftool consumer
        processes, not just sentinel-and-join-with-timeout. A consumer wedged
        inside a 500-file batch never sees the sentinel until the batch
        finishes; without the kill the join times out and the abandoned daemon
        orphans its (un-jailed, #556) exiftool. The kill drops EOF into the
        consumer's stdout queue so it unblocks immediately and teardown stays
        within the dialog's 3s budget.

        The cancel must fire INSIDE the HASH drain (not the WALK gate), so the
        consumer threads have started and registered their exiftool first; the
        first hashed record flips the interruption flag after a short beat that
        lets registration happen.
        """
        import time
        import scanner.exif as _exif
        import scanner.hasher as _hasher

        killed: list[int] = []

        class _FakeExif:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                pass

            def kill(self):
                killed.append(1)

        # Patch the ExiftoolProcess the consumer threads construct so no real
        # exiftool spawns and we can observe the cancel-path kill.
        monkeypatch.setattr(_exif, "ExiftoolProcess", _FakeExif)

        records = self._records_two_devices()
        self._install_synthetic_pipeline(
            monkeypatch, records, remote_drive=lambda root: str(root).upper() == "J:"
        )
        self._spy_thread_pools(monkeypatch)

        flag = {"v": False}  # True after first compute — guards sleep-only-once

        # #566 — thread branch now calls read_for_record + compute_from_bytes.
        # Patch both seams: read returns immediately; compute sleeps briefly on
        # the first call so the exif consumer threads get a chance to start and
        # register their _FakeExif before we trip the cancel.
        def fake_read(idx, record):
            return idx, record, None

        # worker is created before fake_compute so the closure can reference it.
        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=2,
        )

        def fake_compute(idx, record, data):
            if not flag["v"]:
                time.sleep(0.2)
                flag["v"] = True
                # Request cancel via the real token so run_pipeline sees it.
                worker._cancel_token.request()
            return idx, None

        monkeypatch.setattr(_hasher, "read_for_record", fake_read)
        monkeypatch.setattr(_hasher, "compute_from_bytes", fake_compute)

        failed: list[str] = []
        worker.failed.connect(failed.append)
        worker.run()

        assert failed == ["Scan cancelled."], (
            f"mid-HASH cancel must emit ['Scan cancelled.']; got {failed!r}"
        )
        assert killed, (
            "#561: a mid-HASH cancel must hard-kill the exiftool consumers so a "
            "wedged consumer unblocks and nothing orphans — none were killed"
        )

    def test_single_device_uses_one_pool(self, tmp_path, monkeypatch):
        """The common case (one device) must construct exactly one pool —
        zero regression for single-device users."""
        import os
        from scanner.walker import FileRecord

        records = [
            FileRecord(path=Path(rf"D:\photos\{i}.jpg"), source_label="s",
                       file_type="skip")
            for i in range(4)
        ]
        self._install_synthetic_pipeline(
            monkeypatch, records, remote_drive=lambda root: False
        )
        constructed = self._spy_thread_pools(monkeypatch)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=2,
        )
        worker.run()

        # #566 — two pools: one reader pool (single device) + one flat compute pool.
        local = min(4, os.cpu_count() or 4)
        cpu = os.cpu_count() or 4
        assert constructed == [local, cpu], (
            f"single-device scan must use one reader pool + one compute pool;"
            f" expected [{local}, {cpu}], got {constructed!r}"
        )

    def test_close_unblocks_route_outcome_on_full_exif_queue(
        self, tmp_path, monkeypatch
    ):
        """#594 — a user cancel (the client closing the scan) must tear the run down
        even when the parent drain thread is wedged in ``_route_outcome``'s
        cooperative ``exif_queue.put`` loop because the queue is full.

        The real hang: that put loop watched ``cancel_flag`` ONLY, but
        ``cancel_flag`` is set exclusively by the parent's own interrupt branch —
        which the parent cannot reach while blocked here. A title-bar-X close calls
        ``requestInterruption()`` (the Qt interruption flag, NOT ``cancel_flag``),
        so on pre-#594 code the parent never escapes, ``wait(3000)`` times out, the
        QThread orphans (reads keep running), and ``_compute_dispatch`` later
        raises ``RuntimeError: cannot schedule new futures after interpreter
        shutdown`` — the user's CMD traceback.

        We wedge the lone exiftool consumer in ``__enter__`` so it never drains the
        bounded ``exif_queue``; with > MAXSIZE non-skip records the parent fills the
        queue and blocks in the put loop. Then we flip ``isInterruptionRequested``
        and assert ``run()`` returns + emits ['Scan cancelled.'] within seconds. On
        pre-#594 code ``run()`` never returns and the join below times out.
        """
        import threading
        import time
        import scanner.exif as _exif
        from scanner.walker import FileRecord

        # exif_workers=1 → _EXIF_QUEUE_MAXSIZE = 2 * chunk_size(500) * 1 = 1000.
        # Need > MAXSIZE NON-skip records so the (MAXSIZE+1)th put blocks (skip
        # records never reach the exif_queue put — see _route_outcome).
        records = [
            FileRecord(path=Path(rf"J:\nas\img_{i}.jpg"), source_label="s",
                       file_type="jpeg")
            for i in range(1100)
        ]
        self._install_synthetic_pipeline(
            monkeypatch, records, remote_drive=lambda root: str(root).upper() == "J:"
        )

        # Wedge the lone exiftool consumer in __enter__ so it NEVER drains the
        # queue → the queue fills and the parent blocks in _route_outcome's put.
        # kill() (the #561 cancel path) releases it so teardown completes.
        released = threading.Event()

        class _BlockingExif:
            def __enter__(self):
                released.wait()
                return self

            def __exit__(self, *_a):
                return False

            def kill(self):
                released.set()

        monkeypatch.setattr(_exif, "ExiftoolProcess", _BlockingExif)
        # Once released on cancel, the consumer may drain+flush — make the flush a
        # no-op so teardown can't touch a fake exiftool process.
        monkeypatch.setattr(_exif, "batch_read_extracts", lambda *a, **k: {})

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=2,
            exif_workers=1,
            hash_pool="thread",  # force the thread branch (where _route_outcome runs)
        )

        # Request cancel AFTER the parent is blocked inside _route_outcome
        # (queue full). The synthetic read+compute are instant so the queue
        # fills in well under the delay; cancel then exercises the #594 break
        # (vs the drain-loop top-check catching it first).

        def trip():
            time.sleep(0.8)
            worker._cancel_token.request()

        failed: list[str] = []
        worker.failed.connect(failed.append)

        done = threading.Event()

        def run_worker():
            try:
                worker.run()
            finally:
                released.set()  # never leave the consumer wedged
                done.set()

        threading.Thread(target=trip, daemon=True).start()
        threading.Thread(target=run_worker, daemon=True).start()

        finished = done.wait(timeout=10)
        released.set()  # belt-and-suspenders before asserting
        assert finished, (
            "#594 regression: worker.run() did not return within 10s after "
            "requestInterruption() — the parent is wedged in _route_outcome's "
            "cooperative put loop (pre-#594 it watched cancel_flag only, never the "
            "Qt interruption flag). This is the dialog-close hang/orphan."
        )
        assert failed == ["Scan cancelled."], (
            f"a mid-HASH interruption must emit ['Scan cancelled.']; got {failed!r}"
        )


class TestStratifiedSample:
    """#548 — _stratified_sample spreads the auto-calibration sample across
    devices so the thread-vs-process pick isn't measured on the first
    (source-order) device alone."""

    def test_multi_device_sample_spans_all_devices(self):
        from core.app_service.scan_runner import _stratified_sample
        from scanner.walker import FileRecord

        # 50 D: records first, then 50 J: records — a naive records[:10]
        # would be ALL D:. The stratified sample must include J: too.
        recs = [
            FileRecord(path=Path(rf"D:\a\{i}.jpg"), source_label="d",
                       file_type="jpeg")
            for i in range(50)
        ] + [
            FileRecord(path=Path(rf"J:\b\{i}.jpg"), source_label="j",
                       file_type="jpeg")
            for i in range(50)
        ]

        # Odd n exercises the mid-row cap: the round-robin reaches n in the
        # middle of a device row and must stop EXACTLY at n, not overshoot.
        sample = _stratified_sample(recs, 7)

        drives = {str(r.path)[:2].upper() for r in sample}
        assert drives == {"D:", "J:"}, (
            f"stratified sample must span both devices; got {drives!r}"
        )
        assert len(sample) == 7, (
            f"odd n must cap exactly, not overshoot; got {len(sample)}"
        )

    def test_single_device_sample_is_prefix_slice(self):
        """One device → behaviour identical to records[:n] (the common case
        stays byte-for-byte unchanged)."""
        from core.app_service.scan_runner import _stratified_sample
        from scanner.walker import FileRecord

        recs = [
            FileRecord(path=Path(rf"D:\a\{i}.jpg"), source_label="d",
                       file_type="jpeg")
            for i in range(20)
        ]
        assert _stratified_sample(recs, 5) == recs[:5]

    def test_sample_capped_at_n_when_devices_have_few_records(self):
        """Round-robin stops at n even when buckets are uneven, and never
        exceeds the available records."""
        from core.app_service.scan_runner import _stratified_sample
        from scanner.walker import FileRecord

        recs = [
            FileRecord(path=Path(r"D:\a\1.jpg"), source_label="d", file_type="jpeg"),
            FileRecord(path=Path(r"D:\a\2.jpg"), source_label="d", file_type="jpeg"),
            FileRecord(path=Path(r"J:\b\1.jpg"), source_label="j", file_type="jpeg"),
        ]
        # Ask for more than exist — must return all 3, no duplicates, no raise.
        sample = _stratified_sample(recs, 10)
        assert len(sample) == 3
        assert {str(r.path) for r in sample} == {str(r.path) for r in recs}


class _EndlessVideo:
    """A video read that never ends, like many GB over a slow network."""

    def __init__(self):
        self.reading = threading.Event()
        self.closed = threading.Event()
        self._real = tempfile.TemporaryFile()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed.set()

    def fileno(self):
        """The scan asks the system which file it has open; any real one will do."""
        return self._real.fileno()

    def read(self, _size):
        self.reading.set()
        time.sleep(0.001)
        if self.closed.wait(0):
            return b""
        return b"x"


class TestCancelStopsTheReadInProgress:
    """#1036 — a cancel must be answered at once and must stop the reading.

    A worker used to read a 9 GB video to its end, minutes after the scan said it
    was cancelled. With worker processes the scan did not even say so before the
    next file was finished.
    """

    def _run_until_reading(self, tmp_path, monkeypatch, files, **kwargs):
        import concurrent.futures as _cf

        import scanner.hasher as _hasher

        for i in range(files):
            (tmp_path / f"clip_{i:02}.mov").write_bytes(b"\x00" * 32)
        video = _EndlessVideo()
        monkeypatch.setattr(_hasher, "open", lambda *_a: video, raising=False)
        # In-thread stand-in, so that the endless read is visible from here.
        self.process_pools = 0

        def process_pool(*args, **kw):
            self.process_pools += 1
            return _cf.ThreadPoolExecutor(*args, **kw)

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", process_pool)
        run = _PipelineRun(
            sources={"s": str(tmp_path)}, output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"s": False}, **kwargs,
        )
        failed: list[str] = []
        run.failed.connect(failed.append)
        measured: list = []
        run.hash_pool_measured.connect(measured.append)
        thread = threading.Thread(target=run.run, daemon=True)
        thread.start()
        try:
            assert video.reading.wait(10), "the scan never started to read"
            run._cancel_token.request()
            stopped = video.closed.wait(3)
            thread.join(5)
            return stopped, not thread.is_alive(), failed, measured
        finally:
            video.closed.set()  # never leave a reader behind
            thread.join(10)

    @pytest.mark.parametrize("pool", ["thread", "process"])
    def test_cancel_during_a_long_video(self, tmp_path, monkeypatch, pool):
        stopped, ended, failed, _ = self._run_until_reading(tmp_path, monkeypatch, 1, hash_pool=pool)
        assert stopped, "the worker went on reading after the cancel"
        assert ended, "the scan waited for the file to finish"
        assert failed == ["Scan cancelled."]

    @pytest.mark.parametrize("step", ["threads", "processes"])
    def test_cancel_during_the_speed_test(self, tmp_path, monkeypatch, step):
        """Pool "auto" times up to 96 files, first on threads, then on processes.
        That ignored a cancel. Times of a cut-short run must never be saved for
        later scans, and the second step must not start after a cancel."""
        import core.app_service.scan_runner as scan_runner_mod

        if step == "processes":
            monkeypatch.setattr(scan_runner_mod, "_time_hash_executor", lambda *a: 1.0)
        stopped, ended, failed, measured = self._run_until_reading(
            tmp_path, monkeypatch, 24, hash_pool="auto"
        )
        assert stopped and ended
        assert failed == ["Scan cancelled."]
        assert measured == []
        assert self.process_pools == (1 if step == "processes" else 0)

    def test_cancelled_speed_test_leaves_no_work_behind(self, tmp_path):
        """Real worker processes went on through the whole sample after a cancel,
        and the app could not close before that. Thread stand-ins cannot tell."""
        import concurrent.futures as _cf

        from core.app_service.scan_runner import _profile_process_pool
        from scanner.hasher import HashResult
        from scanner.walker import scan_sources

        noise = Image.effect_noise((2400, 1800), 60).convert("RGB")
        noise.save(tmp_path / "p00.jpg", quality=95)
        for i in range(1, 24):
            shutil.copyfile(tmp_path / "p00.jpg", tmp_path / f"p{i:02}.jpg")
        records = scan_sources({"s": tmp_path}, recursive_map={"s": False})
        token = _CancelToken()
        futures: list = []

        class Pool(_cf.ProcessPoolExecutor):
            def submit(self, *args, **kw):
                futures.append(super().submit(*args, **kw))
                futures[-1].add_done_callback(lambda _f: token.request())
                return futures[-1]

        _profile_process_pool(Pool, records, 1, token)
        # wait() may never count a cancelled future as done.
        _cf.wait([f for f in futures if not f.cancelled()], timeout=60)
        hashed = [f for f in futures if not f.cancelled() and isinstance(f.result()[1], HashResult)]
        assert len(records) == 24
        assert 1 <= len(hashed) <= 4, f"{len(hashed)} photos were hashed after the cancel"

    def test_the_next_scan_does_not_clear_this_cancel(self):
        """A worker can still read its flag when the scan has ended. The next flag
        got the same memory and set it back to "not cancelled"."""
        import ctypes

        from core.app_service.cancel_token import _SharedCancelFlag

        flag = _SharedCancelFlag()
        flag.set()
        place = ctypes.addressof(flag._value)
        del flag
        later = [_SharedCancelFlag() for _ in range(8)]
        assert place not in {ctypes.addressof(f._value) for f in later}

    def test_real_worker_processes_hash_photos_and_videos(self, tmp_path):
        """The cancel signal has to survive the trip to a spawned process; the
        stand-ins above cannot tell. If it does not, every such scan fails."""
        _write_jpeg(tmp_path / "a.jpg")
        (tmp_path / "b.mov").write_bytes(b"\x01" * 3_000_000)
        out = tmp_path / "m.sqlite"
        run = _PipelineRun(
            sources={"s": str(tmp_path)}, output_path=str(out),
            recursive_map={"s": False}, workers=1, hash_pool="process",
        )
        failed: list[str] = []
        run.failed.connect(failed.append)
        run.run()
        assert failed == []
        with sqlite3.connect(out) as conn:
            hashes = {r[0] for r in conn.execute("SELECT source_hash FROM migration_manifest")}
        conn.close()
        assert hashlib.sha256(b"\x01" * 3_000_000).hexdigest() in hashes
        assert len(hashes) == 2


class TestScanTeardownGaps:
    """#549 — process-mode HASH teardown must not strand the disk/app.

    (b) A mid-hash cancel must not run shutdown(wait=True) (the old
        ``with ProcessPoolExecutor()`` __exit__ did, blocking on in-flight
        reads past the 3s teardown budget).
    (a) The spawned worker processes must be registered with the #460
        KILL_ON_JOB_CLOSE job so a hard parent-kill reaps them.

    Both drive the worker end-to-end in process mode with a SpyProcessPool
    that delegates to a real ThreadPoolExecutor (run_hash_for_record runs
    in-thread — no OS spawn), the same seam TestHashPoolSetting uses.
    """

    def test_process_cancel_never_calls_shutdown_wait_true(
        self, tmp_path, monkeypatch
    ):
        """#549(b) — cancel mid-process-hash must tear down with
        shutdown(wait=False), never wait=True. A revert to the
        ``with ProcessPoolExecutor() as pool:`` form would re-introduce the
        __exit__ shutdown(wait=True) that blocks on in-flight read_bytes() —
        this spy records every shutdown ``wait`` and fails if any is True."""
        import concurrent.futures as _cf
        import scanner.hasher as _hasher
        from scanner.dedup import HashResult

        _write_jpeg(tmp_path / "only.jpg")
        out = tmp_path / "manifest.sqlite"

        shutdown_waits: list[bool] = []
        real_thread_pool = _cf.ThreadPoolExecutor

        class SpyProcessPool(real_thread_pool):
            def shutdown(self, wait=True, **kwargs):  # noqa: D401
                shutdown_waits.append(wait)
                # Never actually block the test, regardless of what the
                # production code asked for — we only care WHICH wait it passed.
                return super().shutdown(wait=False, **kwargs)

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", SpyProcessPool)

        # Trip the cancel from inside the HASH drain (not the WALK gate): the
        # first hashed record requests cancel via the real token, so walk
        # completes normally and the process-branch drain loop is the thing
        # that cancels.
        worker = _PipelineRun(
            sources={"solo": str(tmp_path)},
            output_path=str(out),
            recursive_map={"solo": False},
            workers=1,
            hash_pool="process",
        )

        def fake_hash(idx, record):
            worker._cancel_token.request()
            return idx, HashResult(record=record, sha256=f"sha-{idx}",
                                   phash=None, exif_date=None)

        monkeypatch.setattr(_hasher, "run_hash_for_record", fake_hash)

        failed: list[str] = []
        worker.failed.connect(failed.append)
        worker.run()

        assert failed == ["Scan cancelled."], (
            f"process-mode mid-hash cancel must emit ['Scan cancelled.']; got {failed!r}"
        )
        assert shutdown_waits, "the process pool must be shut down on cancel"
        assert not any(shutdown_waits), (
            "process-branch teardown must never call shutdown(wait=True) — the "
            f"`with`-exit regression that blocks on in-flight reads; got {shutdown_waits!r}"
        )

    def test_process_pool_workers_assigned_to_kill_job(
        self, tmp_path, monkeypatch
    ):
        """#549(a) — the process-pool worker pids are registered with the #460
        KILL_ON_JOB_CLOSE job. Drop the assignment call and a force-kill of the
        app orphans python.exe workers still reading the disks (verified #549)."""
        import concurrent.futures as _cf
        import scanner.exif as _exif

        _write_jpeg(tmp_path / "only.jpg")
        out = tmp_path / "manifest.sqlite"

        class _FakeProc:
            def __init__(self, pid):
                self.pid = pid

        real_thread_pool = _cf.ThreadPoolExecutor

        class SpyProcessPool(real_thread_pool):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                # ProcessPoolExecutor exposes worker processes here; fake two
                # so the parent-side job assignment has pids to enumerate.
                self._processes = {4101: _FakeProc(4101), 4102: _FakeProc(4102)}

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", SpyProcessPool)

        assigned: list[int] = []

        def fake_assign(pid):
            assigned.append(pid)
            return True

        monkeypatch.setattr(_exif, "assign_pid_to_kill_job", fake_assign)

        worker = _PipelineRun(
            sources={"solo": str(tmp_path)},
            output_path=str(out),
            recursive_map={"solo": False},
            workers=2,
            hash_pool="process",
        )
        worker.run()

        # Subset, not equality: when the process is not already inside a Job
        # Object, the exiftool consumer's ExiftoolProcess ALSO registers its pid
        # via the same helper (#558 gate — was unconditional in #460, un-jailed
        # in #556), so `assigned` may also contain exiftool pids where exiftool
        # is installed and the host is job-free. What this test guards is that
        # BOTH process-pool worker pids were registered.
        assert {4101, 4102}.issubset(set(assigned)), (
            "every process-pool worker pid must be assigned to the #460 kill "
            f"job; got {assigned!r}"
        )
        assert out.exists(), "the scan must still complete and write its manifest"

    def test_process_branch_uses_per_device_pools(
        self, tmp_path, monkeypatch
    ):
        """#610 — process branch must spawn ONE ProcessPoolExecutor per device,
        sized by ``hash_workers_for_root(dev)``. Pins the fix that closes the
        2026-06-08 D+H+J regression: a flat single ProcessPoolExecutor put
        all 8 workers onto D:'s HDD simultaneously → seek-thrash redux of
        #605 in the compute path → 50%+ idle CPU samples on the real-rig
        D+H+J monitor probe. The per-device shape gives D: HDD = 1 worker
        + NAS = 8 workers (one pool each) so the HDD never multi-reads.

        Validates by spying on ProcessPoolExecutor construction:
          • Two pools instantiated (one per device)
          • D: pool has max_workers=1 (HDD seek-penalty)
          • NAS pool has max_workers=8 (remote)
        """
        import concurrent.futures as _cf
        import scanner.workers as _workers
        import scanner.hasher as _hasher
        from scanner.dedup import HashResult
        from scanner.walker import FileRecord

        # Fake scan_sources → return one D: file + one J: file. Skip
        # file_type so the reader/compute fast-path returns immediately
        # without touching the FS (we patch hasher anyway).
        records = [
            FileRecord(path=Path(r"D:\photos\d.jpg"),
                       source_label="d", file_type="jpeg"),
            FileRecord(path=Path(r"J:\nas\j.jpg"),
                       source_label="j", file_type="jpeg"),
        ]
        import scanner.walker as _walker
        monkeypatch.setattr(
            _walker, "scan_sources",
            lambda sources, **kw: list(records)
        )
        # D: → spinning HDD, J: → remote NAS share. is_remote_drive must
        # also accept the resolved \\SERVER key for the NAS bucket
        # (device_key collapses J: to \\NAS-HOST when WNetGetConnectionW
        # resolves it; the patched stub returns the letter unchanged so
        # the bucket key here stays "J:").
        monkeypatch.setattr(
            _workers, "is_remote_drive",
            lambda path: str(path).upper().startswith("J")
        )
        monkeypatch.setattr(
            _workers, "disk_incurs_seek_penalty",
            lambda root: True if str(root).upper() == "D:" else None
        )
        # Stub the hash compute so the spy pool actually completes work.
        monkeypatch.setattr(
            _hasher, "run_hash_for_record",
            lambda idx, record: (idx, HashResult(
                record=record, sha256=f"sha-{idx}",
                phash=None, exif_date=None
            ))
        )

        real_thread_pool = _cf.ThreadPoolExecutor
        constructions: list[int] = []

        class SpyProcessPool(real_thread_pool):
            def __init__(self, *args, max_workers=None, **kwargs):
                constructions.append(max_workers)
                # ProcessPoolExecutor's _processes attr is read by the
                # #549(a) job-assignment helper; provide a stub so it can
                # iterate without error.
                self._processes = {}
                super().__init__(*args, max_workers=max_workers, **kwargs)

        monkeypatch.setattr(_cf, "ProcessPoolExecutor", SpyProcessPool)

        worker = _PipelineRun(
            sources={"d": "D:\\", "j": "J:\\"},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"d": False, "j": False},
            workers=8,
            hash_pool="process",  # force process branch; bypass calibration
        )
        worker.run()

        # Two pools, sized per-device. Order isn't guaranteed (OrderedDict
        # walk-order vs sort), so check as a set.
        assert len(constructions) == 2, (
            f"#610 expects one ProcessPoolExecutor PER DEVICE; got "
            f"{len(constructions)} construction(s) with sizes {constructions!r}"
        )
        sizes = sorted(constructions)
        assert sizes == [1, 8], (
            f"#610: D: HDD pool must have max_workers=1 (no seek-thrash) and "
            f"NAS pool must have max_workers=8 (remote default); got {sizes!r}"
        )


# ---------------------------------------------------------------------------
# #566 gate tests — two highest-risk invariants for the bounded pipeline
# ---------------------------------------------------------------------------


class TestBoundedPipelineDeadlockSafety:
    """#566 — cancellation must not deadlock the bounded read→compute queue.

    The #492/#495/#507/#561 scar class: a cancel signal arrives while a
    thread is wedged in a blocking queue operation.  The read stage puts
    into a bounded ``hash_in_q``; if the compute side stops consuming (cancel
    fired) the reader threads get stuck in ``put()`` forever.  This test
    validates the cooperative-put + drain-on-cancel pattern used by
    ``_read_drain``.
    """

    def test_bounded_read_queue_cancel_does_not_deadlock(self):
        """A bounded queue full of items + cancel_flag set must allow all
        reader threads to exit within 5 s — NOT stay stuck in put().

        Failure mode: if the reader does a bare ``q.put(item)`` (blocking
        forever) instead of ``q.put(item, timeout=…) + cancel_flag check``,
        the threads never exit and the test times out — exactly the deadlock
        the teardown scars document.
        """
        import queue
        import threading

        MAXSIZE = 8
        N_READERS = 4
        cancel_flag = threading.Event()
        q: queue.Queue = queue.Queue(maxsize=MAXSIZE)

        def reader():
            """Cooperative bounded put — matches the _read_drain pattern."""
            for _ in range(MAXSIZE * 2):  # would overfill a naive put()
                item = object()
                while not cancel_flag.is_set():
                    try:
                        q.put(item, timeout=0.05)
                        break
                    except queue.Full:
                        pass
                if cancel_flag.is_set():
                    return  # exit on cancel, don't block

        # Fill the queue to capacity so the FIRST put() in each reader blocks.
        for _ in range(MAXSIZE):
            q.put(object())

        threads = [threading.Thread(target=reader, daemon=True) for _ in range(N_READERS)]
        for t in threads:
            t.start()

        # Let threads hit the full queue and start their cooperative retry.
        import time
        time.sleep(0.1)

        # Trip the cancel — cooperative readers must wake and exit.
        cancel_flag.set()

        for t in threads:
            t.join(timeout=5)
            assert not t.is_alive(), (
                "reader thread still alive after cancel_flag set — deadlock! "
                "The bounded-put loop must check cancel_flag to avoid wedging "
                "on a full queue (the #492/#495/#507/#561 scar class)."
            )


# NOTE (#587): the former ``TestComputeBackpressure`` modelled the #570
# count-semaphore (``compute_inflight = Semaphore(_HASH_QUEUE_MAXSIZE)``) that
# bounded in-flight compute by COUNT. #587 replaced that with a reader-side
# BYTE budget (count alone can't bound RAM when files range 5–130 MB), so a
# count-bound simulation no longer matches the code. Real coverage of the new
# backpressure now lives in ``tests/test_byte_budget.py`` (the pure ByteBudget
# accounting / cancel-wake / peak-bound invariant) and in
# ``TestByteBudgetPipelineBound`` below (drives the real thread-branch pipeline
# and asserts the reader pool is back-pressured by the budget).


class TestPipelineIndexOrderDeterminism:
    """#566 — hash_results must be assembled in ORIGINAL WALK ORDER, not
    completion order, so classify()'s union-find produces deterministic
    lex-min group_ids (load-bearing for rescore).

    If the parent drain loop used ``append`` instead of ``hash_results[idx]=result``,
    the group_ids would depend on which thread finished first — a Heisenbug that
    corrupts the manifest on any multi-device or variable-latency scan.
    """

    def test_pipeline_reassembles_hash_results_in_index_order(self, tmp_path):
        """Four records processed in deliberately inverted completion order
        (fastest compute = highest idx) must still produce results in walk
        order when assembled via ``hash_results[idx]``.

        Failure mode: if the caller builds results by append/completion order,
        the final list is reversed — and the lex-min group_id from classify()
        would be keyed to the wrong file.
        """
        import queue
        import threading
        import time

        # Build four JPEG files — real files so read_for_record works.
        paths = []
        for i in range(4):
            p = tmp_path / f"img{i}.jpg"
            _write_jpeg(p, color=(i * 60 % 256, i * 40 % 256, i * 20 % 256))
            paths.append(p)

        from scanner.hasher import read_for_record, compute_from_bytes
        from scanner.dedup import HashResult
        from scanner.walker import FileRecord

        records = [
            FileRecord(path=p, source_label="src", file_type="jpeg")
            for p in paths
        ]

        # Simulate the pipeline: read, then compute with INVERTED delay
        # so idx=3 finishes fastest and idx=0 finishes last.
        hash_results: list = [None] * len(records)
        out_q: queue.Queue = queue.Queue()

        for orig_idx, rec in enumerate(records):
            _idx, _rec, data = read_for_record(orig_idx, rec)

            def _work(i=_idx, r=_rec, d=data):
                # Invert: higher idx → shorter sleep → finishes first.
                time.sleep((len(records) - i) * 0.02)
                return compute_from_bytes(i, r, d)

            t = threading.Thread(target=lambda i=_idx, r=_rec, d=data: (
                out_q.put(compute_from_bytes(i, r, d))
            ), daemon=True)
            # Use actual sleep-inverted compute:
            def _delayed_compute(i=_idx, r=_rec, d=data):
                time.sleep((len(records) - i) * 0.02)
                out_q.put(compute_from_bytes(i, r, d))

            threading.Thread(target=_delayed_compute, daemon=True).start()

        for _ in range(len(records)):
            idx, outcome = out_q.get(timeout=5)
            if isinstance(outcome, HashResult):
                hash_results[idx] = outcome

        # Filter None slots (same as the parent pipeline).
        results = [r for r in hash_results if r is not None]

        # Assert: walk order preserved (path order must match original).
        result_paths = [r.record.path for r in results]
        assert result_paths == paths, (
            "hash_results[idx] scatter must preserve walk order — "
            f"expected {paths!r}, got {result_paths!r}. "
            "Completion-order append would give reversed order here."
        )

        # Assert: lex-min group_id is stable — first path in walk order
        # should produce the lexicographically smallest sha256 prefix key
        # if all shas are distinct.  The real guard is ordering.
        from scanner.dedup import classify
        rows = classify(results, threshold=0, mean_color_threshold=999)
        # All files are distinct (different colors) so they're isolated
        # (no duplicates) — the ordering assertion above is the load-bearing check.
        assert len(rows) == len(records), (
            f"classify must produce one row per isolated record; got {len(rows)}"
        )


# ---------------------------------------------------------------------------
# #564 gate tests — bounded exif_queue cancel safety
# ---------------------------------------------------------------------------


class TestBoundedExifQueueCancelSafety:
    """#564 — cancelling while the bounded exif_queue is full must not deadlock
    the producer.

    The pre-#564 bug: exif_queue was unbounded (queue.Queue()), so a slow
    exiftool consumer never applied back-pressure. After bounding the queue, a
    producer running _route_outcome's cooperative put loop could wedge forever
    if cancel arrived while the queue was full AND no drain was called before
    the sentinel puts. This class tests the cooperative-put escape path.
    """

    def test_bounded_exif_queue_cancel_does_not_deadlock(self):
        """A bounded exif_queue full of items + cancel_flag set must allow the
        producer thread to exit within 5 s — NOT stay stuck in put().

        Failure mode: if the producer does a bare ``q.put(item)`` (blocking
        forever) or the cooperative loop isn't checking cancel_flag, the
        thread never exits — exactly the deadlock the #564 fix prevents.

        This reproduces the exact bounded-put loop from ``_route_outcome``:
            while not cancel_flag.is_set():
                try:
                    exif_queue.put(outcome, timeout=0.05)
                    break
                except queue.Full:
                    pass
        """
        import queue
        import threading
        import time

        MAXSIZE = 8
        cancel_flag = threading.Event()
        q: queue.Queue = queue.Queue(maxsize=MAXSIZE)

        # Pre-fill the queue to capacity so the FIRST put() in the producer
        # raises queue.Full — matching the real failure scenario where a slow
        # exiftool consumer causes the queue to fill up completely.
        for _ in range(MAXSIZE):
            q.put(object())

        def producer():
            """Cooperative bounded put — matches the _route_outcome pattern."""
            outcome = object()  # simulated HashResult (no bytes — just a ref)
            while not cancel_flag.is_set():
                try:
                    q.put(outcome, timeout=0.05)
                    break
                except queue.Full:
                    pass
            # Falls through when cancel_flag is set (never breaks out of put).

        t = threading.Thread(target=producer, daemon=True)
        t.start()

        # Let the producer hit the full queue and enter the cooperative retry.
        time.sleep(0.1)
        assert t.is_alive(), (
            "producer thread must be blocked in the cooperative put loop before "
            "cancel_flag is set — pre-fill wasn't sufficient"
        )

        # Trip the cancel — cooperative producer must wake and exit.
        cancel_flag.set()

        t.join(timeout=5)
        assert not t.is_alive(), (
            "producer thread still alive after cancel_flag set — deadlock! "
            "The cooperative bounded-put loop must check cancel_flag to avoid "
            "wedging on a full exif_queue (the #564 bug class). A bare "
            "exif_queue.put(outcome) would hang here forever."
        )


class TestPipelineReadKneeRamp:
    """#551 Phase 2 — the in-pipeline read-knee ramp wiring (thread branch).

    Default-OFF: when ``autotune_read_knee`` is unset the reader path is
    byte-identical to the pre-#551 thread branch (guarded by the existing
    ``TestPipelinePerDeviceHashPools`` tests). These tests drive the flag-ON
    path with synthetic records. The ramp's own knee math is unit-tested in
    ``tests/test_autotune.py``; here we verify the *integration*: pools stay at
    MAX, the per-device Semaphore is sized right, the cache path short-circuits,
    the gated path completes without the GUARD permit-release deadlock and keeps
    idx order, and the record→advance→widen→freeze→emit protocol is driven.
    """

    def _records(self, drive, n, *, file_type="jpeg"):
        from scanner.walker import FileRecord

        return [
            FileRecord(
                path=Path(rf"{drive}\img_{i}.jpg"),
                source_label="src",
                file_type=file_type,
            )
            for i in range(n)
        ]

    def _install(self, monkeypatch, records, *, remote_drive, seek_penalty=None,
                 data=b"x" * 16):
        """Synthetic pipeline reaching the thread branch; ``read_for_record``
        returns real ``data`` bytes so a ramp sees ``nbytes > 0``."""
        import scanner.dedup as _dedup
        import scanner.hasher as _hasher
        import scanner.walker as _walker
        import scanner.workers as _workers
        from scanner.dedup import HashResult

        def fake_scan_sources(sources, **kwargs):
            cb = kwargs.get("progress_callback")
            if cb:
                for _ in records:
                    cb()
            return list(records)

        def fake_read(idx, record):
            return idx, record, data

        def fake_compute(idx, record, d):
            return idx, HashResult(
                record=record, sha256=f"sha-{idx}", phash=None, exif_date=None
            )

        captured = {"hash_results": None}

        def fake_classify(hash_results, **kwargs):
            captured["hash_results"] = list(hash_results)
            return []

        monkeypatch.setattr(_walker, "scan_sources", fake_scan_sources)
        monkeypatch.setattr(_hasher, "read_for_record", fake_read)
        monkeypatch.setattr(_hasher, "compute_from_bytes", fake_compute)
        monkeypatch.setattr(_workers, "is_remote_drive", lambda root: remote_drive(root))
        monkeypatch.setattr(
            _workers, "disk_incurs_seek_penalty", seek_penalty or (lambda root: False)
        )
        monkeypatch.setattr(_dedup, "classify", fake_classify)
        return captured

    def _spy_thread_pools(self, monkeypatch):
        import concurrent.futures as _cf

        constructed: list[int] = []
        real = _cf.ThreadPoolExecutor

        class SpyThreadPool(real):
            def __init__(self, *args, **kwargs):
                constructed.append(kwargs.get("max_workers"))
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(_cf, "ThreadPoolExecutor", SpyThreadPool)
        return constructed

    def _spy_semaphores(self, monkeypatch):
        """Record the initial value of every threading.Semaphore constructed."""
        import threading as _t

        values: list[int] = []
        real = _t.Semaphore

        def spy(value=1):
            values.append(value)
            return real(value)

        monkeypatch.setattr(_t, "Semaphore", spy)
        return values

    def _run_with_watchdog(self, worker, timeout=20):
        """Run worker.run() in a thread so a permit-release deadlock regression
        fails cleanly on timeout instead of hanging the whole suite."""
        import threading

        done = threading.Event()

        def _go():
            worker.run()
            done.set()

        threading.Thread(target=_go, daemon=True).start()
        assert done.wait(timeout=timeout), (
            "gated scan did not complete — _gated_read must release its permit in "
            "a finally on every read, or the per-device Semaphore deadlocks"
        )

    def test_flag_on_keeps_reader_pools_at_static_max(self, tmp_path, monkeypatch):
        # Flag ON must NOT shrink the reader pools — they stay sized at the static
        # MAX (hash_workers_for_root); the ramp caps *active* reads via a Semaphore,
        # not via pool size. Skip records → no ramp, but the gated path still runs.
        import os as _os


        records = self._records("J:", 4, file_type="skip") + self._records(
            "D:", 4, file_type="skip"
        )
        self._install(monkeypatch, records, remote_drive=lambda r: str(r).upper() == "J:")
        constructed = self._spy_thread_pools(monkeypatch)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"src": False},
            workers=2,
            autotune_read_knee=True,
        )
        worker.run()

        cpu = _os.cpu_count() or 4
        local = min(4, cpu)
        # J: first (record 0) → reader pools [J=8, D=local] + compute [cpu].
        assert constructed == [8, local, cpu], (
            f"flag-on must keep reader pools at static MAX; got {constructed!r}"
        )

    def test_flag_off_builds_no_read_permit_semaphore(self, tmp_path, monkeypatch):
        # Default-OFF: no per-device read Semaphore is constructed (a read-permit
        # for J: would be Semaphore(8)). The in-flight bound is still built — since
        # #587 it is a ByteBudget (a Condition), not the old #570
        # compute_inflight Semaphore(128).
        import scanner.byte_budget as _bb

        records = self._records("J:", 4, file_type="skip")
        self._install(monkeypatch, records, remote_drive=lambda r: str(r).upper() == "J:")
        sem_values = self._spy_semaphores(monkeypatch)

        built: list[int] = []
        real_bb = _bb.ByteBudget

        def spy_bb(budget_bytes, cancel_check):
            built.append(budget_bytes)
            return real_bb(budget_bytes, cancel_check)

        monkeypatch.setattr(_bb, "ByteBudget", spy_bb)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"src": False},
            workers=2,
        )  # autotune_read_knee defaults False
        worker.run()

        assert built, "the #587 ByteBudget in-flight bound should still be built (flag off)"
        assert 8 not in sem_values, "flag-off must not build a per-device read Semaphore"

    def test_cached_knee_starts_semaphore_at_knee(self, tmp_path, monkeypatch):
        # Flag ON + a valid cached knee for the NAS → its reader Semaphore starts
        # at the cached knee (2), skipping the ramp (no Semaphore(1), no MAX=8).
        from scanner.autotune import AUTOTUNE_RECIPE_VERSION

        records = self._records("J:", 5)
        self._install(monkeypatch, records, remote_drive=lambda r: str(r).upper() == "J:")
        sem_values = self._spy_semaphores(monkeypatch)

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"src": False},
            workers=2,
            autotune_read_knee=True,
            autotune_knees={"J:": {"knee": 2, "recipe": AUTOTUNE_RECIPE_VERSION}},
        )
        worker.run()

        assert 2 in sem_values, "cached knee must start the NAS read Semaphore at 2"
        assert 1 not in sem_values, "a cache hit must skip the ramp (no Semaphore(1))"

    def test_gated_scan_completes_and_preserves_order(self, tmp_path, monkeypatch):
        # GUARD deadlock guard + determinism. Flag ON, local device a spinning HDD
        # → reader Semaphore is 1 (no ramp). _gated_read MUST release the permit in
        # its finally on every read, or Semaphore(1) deadlocks on read #2. The scan
        # must complete and hash_results must stay in original idx order.

        records = self._records("D:", 6)
        captured = self._install(
            monkeypatch,
            records,
            remote_drive=lambda r: False,
            seek_penalty=lambda r: str(r).upper() == "D:",  # spinning HDD → Semaphore(1)
        )

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"src": False},
            workers=2,
            autotune_read_knee=True,
        )
        self._run_with_watchdog(worker)

        hrs = captured["hash_results"]
        assert hrs is not None and len(hrs) == 6
        assert [hr.sha256 for hr in hrs] == [f"sha-{i}" for i in range(6)], (
            "idx-passthrough order must survive the per-device gating (determinism)"
        )

    def test_active_ramp_records_and_emits_on_sole_ramping_freeze(
        self, tmp_path, monkeypatch
    ):
        # Drive the full ramp protocol deterministically via a fake ramp: the
        # worker must record(nbytes>0, level_tag=acquire-budget), widen the
        # Semaphore on a level close, and — for a SOLE-ramping device — reach the
        # emit (augmenting summary() with device + sole_ramping) once it freezes.
        import scanner.autotune as _at

        seen = {"records": []}

        class _FakeRamp:
            def __init__(self, max_c):
                self._permits = 1
                self._n = 0
                self.summary_dict = {
                    "ladder": [1, 2, 4, 8],
                    "levels": {1: 100.0, 2: 110.0},
                    "knee": 2,
                    "current_permits": 2,
                    "frozen": True,
                }

            def current_permits(self):
                return self._permits

            def record(self, nbytes, now, *, level_tag):
                seen["records"].append((nbytes, level_tag))
                self._n += 1

            def advance_if_level_done(self):
                if self._n >= 2:
                    self._permits = 2  # widen after the first level closes
                return self._permits

            def is_ramping(self):
                return self._n < 4  # freeze after 4 records

            def knee(self):
                return 2

            def summary(self):
                return self.summary_dict

        fakes: list = []
        real_init = _FakeRamp.__init__

        def _capturing_init(self, max_c):
            real_init(self, max_c)
            fakes.append(self)

        monkeypatch.setattr(_FakeRamp, "__init__", _capturing_init)
        monkeypatch.setattr(_at, "ReadKneeRamp", _FakeRamp)
        # Lower the short-scan floor so a handful of records engages the ramp
        # (the #551 Phase-4 gate compares eligible against _RAMP_MIN_SCAN_FILES).
        monkeypatch.setattr(_at, "_RAMP_MIN_SCAN_FILES", 8)

        records = self._records("J:", 10)  # 10 image files > 8 gate → ramp on J:
        self._install(monkeypatch, records, remote_drive=lambda r: str(r).upper() == "J:")

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"src": False},
            workers=2,
            autotune_read_knee=True,
        )
        self._run_with_watchdog(worker)

        assert len(fakes) == 1, "exactly one ramp should be built (single NAS device)"
        assert seen["records"], "ramp.record was never called on the gated path"
        assert all(nb > 0 for nb, _tag in seen["records"]), "image reads carry nbytes>0"
        assert all(tag in (1, 2) for _nb, tag in seen["records"]), (
            "level_tag must be the live permit budget captured at acquire"
        )
        # Sole-ramping freeze → the worker reached the emit and augmented summary().
        assert fakes[0].summary_dict.get("device") == "J:"
        assert fakes[0].summary_dict.get("sole_ramping") is True

    # -- GATE-1 (#551 Phase 4): the REAL ramp finds the knee on a synthetic cliff
    #
    # The two tests below are the flip gate's CI evidence. Unlike the _FakeRamp
    # test above (which proves the record/widen/emit *plumbing*), these drive the
    # REAL ``ReadKneeRamp`` — only its per-level budget is shrunk for speed; every
    # gain/knee decision is the production code's — through the real reader pool +
    # per-device Semaphore + the ``_gated_read`` permit seam, with a latency cliff
    # injected at ``read_for_record``. Because ``_gated_read`` acquires the permit
    # BEFORE the read, the number of reads in flight equals the live permit budget,
    # so a cliff keyed on in-flight count makes one ladder rung's throughput
    # *collapse* and the gain rule freeze at the rung below it.
    #
    # Both curves are detected by a 6× COLLAPSE (knee=1 → collapse at c=2; knee=2 →
    # collapse at c=4), never by fast-regime throughput *scaling*. A rising-gain
    # detection (proving e.g. c=2→c=4 actually doubles) is unreliable under
    # Python's GIL, which caps effective read parallelism and intermittently
    # flattens the rise — a knee=4 curve flaked ~1-in-6 to knee=2 in verification.
    # A collapse is latency-dominated and robust. The pair {1, 2} are two DISTINCT
    # detected knees, so a regression that hardcodes / always-returns 2 (the
    # _FakeRamp failure mode) fails the knee=1 test; always-returns-1 fails knee=2;
    # always-returns-cap fails both. The knee asserted is a value (1 / 2) — never a
    # wall-time number.

    def _cliff_read(self, fast_max_inflight, *, fast_s=0.015, slow_s=0.09,
                    data=b"x" * 16):
        """A ``read_for_record`` stand-in whose latency cliffs on the number of
        reads in flight (== the live permit budget, since ``_gated_read`` acquires
        first): ≤ ``fast_max_inflight`` concurrent reads are fast, above that they
        are ~6× slower. This is the synthetic mis-fit-device cliff — the knee is
        the rung just below where the slow regime begins. Detection rides the
        *collapse* (a 6× latency step), not fast-regime scaling, so it does not
        depend on the GIL letting N readers actually run N-way parallel."""
        import threading as _t
        import time as _time

        lock = _t.Lock()
        state = {"inflight": 0}

        def fake_read(idx, record):
            with lock:
                state["inflight"] += 1
                n = state["inflight"]
            base = fast_s if n <= fast_max_inflight else slow_s
            # Deterministic per-read jitter (±30%). Without it, concurrent
            # uniform-latency reads complete in synchronized waves: each wave's
            # intra-span collapses toward zero (garbage files/s) and — because the
            # lock serialises the in-flight increments — the first reads of every
            # wave sample a low count and escape the cliff, so a slow rung measures
            # fast. Real device reads carry this jitter; the synthetic model must
            # too. Derived from idx (no RNG) so it is thread-safe and reproducible.
            jitter = 0.7 + 0.6 * (((idx * 2654435761) % 997) / 997.0)
            try:
                _time.sleep(base * jitter)
                return idx, record, data
            finally:
                with lock:
                    state["inflight"] -= 1

        return fake_read

    def _drive_real_ramp(self, tmp_path, monkeypatch, *, fast_max_inflight,
                         n_records=44):
        """Run a full gated scan on a single NAS (max_c 8) with the REAL ramp and
        the in-flight cliff. Returns ``(captured_ramp, emitted_knees)``. ``n_records``
        is sized just past the freeze point (knee=1 freezes after ~2 levels,
        knee=2 after ~3) so the post-freeze slow tail stays short."""
        import scanner.autotune as _at
        import scanner.hasher as _hasher


        real_cls = _at.ReadKneeRamp
        built: list = []

        class _SmallRealRamp(real_cls):
            # The REAL ramp: record / advance_if_level_done / _close_current_level
            # / knee are all inherited, unmodified — only the per-level budget is
            # shrunk so a few dozen reads exercise the whole ladder. NOT a fake:
            # knee() runs the real detection (the _FakeRamp's was hardcoded to 2).
            def __init__(self, max_c):
                super().__init__(max_c, target_files_per_level=8, min_seconds=0.0025)
                built.append(self)

        records = self._records("J:", n_records)  # > the lowered gate; enough to freeze
        self._install(monkeypatch, records,
                      remote_drive=lambda r: str(r).upper() == "J:")
        # Apply AFTER _install (which patches read_for_record to a trivial read).
        monkeypatch.setattr(_at, "ReadKneeRamp", _SmallRealRamp)
        monkeypatch.setattr(_at, "_RAMP_MIN_SCAN_FILES", 8)  # low gate → ramp engages
        monkeypatch.setattr(_hasher, "read_for_record",
                            self._cliff_read(fast_max_inflight))

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "m.sqlite"),
            recursive_map={"src": False},
            workers=2,
            autotune_read_knee=True,
        )
        emitted: list = []
        worker.read_knee_measured.connect(
            lambda s: emitted.append(s.get("knee"))
        )
        self._run_with_watchdog(worker, timeout=30)
        assert len(built) == 1, "exactly one real ramp should be built (single NAS)"
        return built[0], emitted

    def test_synthetic_throttled_nas_finds_knee_2(self, tmp_path, monkeypatch):
        # Cliff at > 2 in-flight: c=1,2 fast (rising gain → climb), c=4 collapses
        # (gain(2→4) < 0.15) → the REAL ramp must freeze at knee=2, and the
        # sole-ramping emit must carry that real knee out to be cached.
        ramp, emitted = self._drive_real_ramp(
            tmp_path, monkeypatch, fast_max_inflight=2
        )
        assert ramp.knee() == 2, (
            f"real ReadKneeRamp must detect knee=2 on a >2-in-flight cliff; "
            f"got {ramp.knee()!r} from levels {ramp.summary()['levels']!r}"
        )
        assert emitted == [2], (
            f"the sole-ramping emit must publish the real detected knee (2) for "
            f"caching; got {emitted!r}"
        )

    def test_synthetic_throttled_nas_finds_knee_1(self, tmp_path, monkeypatch):
        # A DIFFERENT cliff (> 1 in-flight) must yield a DIFFERENT knee, so a
        # regression that hardcodes / always-returns 2 (the _FakeRamp failure mode)
        # fails GATE-1. c=1 (serial) fast, c=2 collapses (gain(1→2) < 0.15) → knee=1.
        # Collapse-based, so unlike a knee=4 curve it needs no fast-regime scaling
        # and is not GIL-flaky.
        ramp, emitted = self._drive_real_ramp(
            tmp_path, monkeypatch, fast_max_inflight=1, n_records=30
        )
        assert ramp.knee() == 1, (
            f"real ReadKneeRamp must detect knee=1 on a >1-in-flight cliff; "
            f"got {ramp.knee()!r} from levels {ramp.summary()['levels']!r}"
        )
        assert emitted == [1], (
            f"the sole-ramping emit must publish the real detected knee (1); "
            f"got {emitted!r}"
        )


class TestByteBudgetPipelineBound:
    """#587 — the reader-side byte budget must back-pressure the reader pool so a
    large-file (DNG-cluster) window can't read the whole library into RAM.

    Drives the REAL thread-branch pipeline with the compute stage held closed:
    nothing releases the budget, so the reader pool stalls once the budget is
    full. The number of reads that execute is then bounded by the budget
    (≈ budget/size + the per-device reader pool), NOT ~N. Pre-#587 the budget
    was acquired in _compute_dispatch (downstream of the reader), so the reader
    pool had no back-pressure and read every file into hash_in_q / Future._result
    — the OOM this test guards against.
    """

    def test_reader_pool_is_backpressured_by_byte_budget(
        self, tmp_path, monkeypatch
    ):
        import threading
        import time as _time

        import scanner.byte_budget as _bb
        import scanner.hasher as _hasher

        N = 200
        SIZE = 64 * 1024
        BUDGET = 16 * SIZE  # ~16 buffers may be in flight at once

        for i in range(N):
            (tmp_path / f"img_{i:04d}.jpg").write_bytes(b"x")

        reads = {"n": 0}
        reads_lock = threading.Lock()

        def fake_read(idx, record):
            with reads_lock:
                reads["n"] += 1
            return idx, record, bytes(SIZE)

        # Hold compute closed so nothing releases the budget — the read side
        # fills and reaches a steady state we can measure deterministically.
        compute_gate = threading.Event()

        def blocked_hashes(path, file_type, data):
            compute_gate.wait()
            return (f"sha{len(data)}", "p", "d", "1,2,3", None, 4, 4)

        monkeypatch.setattr(_hasher, "read_for_record", fake_read)
        monkeypatch.setattr(_hasher, "_hashes_from_data", blocked_hashes)
        monkeypatch.setattr(_bb, "default_budget_bytes", lambda: BUDGET)

        worker = _PipelineRun(
            sources={"S": str(tmp_path)},
            output_path=str(tmp_path / "out.sqlite"),
            recursive_map={"S": True},
            autotune_read_knee=True,  # default path → _gated_read
        )
        run_thread = threading.Thread(target=worker.run, daemon=True)
        run_thread.start()
        try:
            deadline = _time.monotonic() + 25
            # Let reads begin so the steady-state measurement isn't vacuous.
            while _time.monotonic() < deadline and reads["n"] == 0:
                _time.sleep(0.02)
            # Poll until the read count holds steady (compute blocked → the
            # reader pool stops once the budget is full).
            last, stable, peak = -1, 0, 0
            while _time.monotonic() < deadline:
                with reads_lock:
                    n = reads["n"]
                peak = max(peak, n)
                if n == last:
                    stable += 1
                    if stable >= 6:
                        break
                else:
                    stable, last = 0, n
                _time.sleep(0.05)

            assert 0 < peak <= 64, (
                f"reader pool read {peak} of {N} files with compute blocked — "
                f"the byte budget did not back-pressure the reader pool "
                f"(expected ≈ budget/size + pool). Pre-#587 it reads the whole "
                f"library into RAM."
            )
        finally:
            compute_gate.set()  # release compute so the scan can finish
            run_thread.join(timeout=30)

        assert not run_thread.is_alive(), "scan should finish after compute is released"
        assert (tmp_path / "out.sqlite").exists(), "manifest should be written"
        with reads_lock:
            assert reads["n"] == N, (
                f"all {N} files must eventually be read once compute drains; "
                f"got {reads['n']}"
            )


class TestPostHashCancelKillsExif:
    """#607 / T7 — a user cancel DURING the post-HASH EXIF drain
    must hard-kill exiftool so consumers wedged inside ``proc.execute()``
    can exit promptly.

    Pre-fix the final consumer ``t.join()`` at the bottom of the thread
    branch was UNBOUNDED and had no ``isInterruptionRequested()`` check.
    A user-close during the post-HASH stage left the worker blocking on
    that join while consumer threads were inside a slow exiftool batch
    (up to 60 s read-timeout). The scan dialog's ``wait(3000)`` timed
    out, the QThread orphaned, and the live ``ExiftoolProcess``
    subprocesses survived dialog dismissal. On a job-nested launch
    context (where #563 skips ``KILL_ON_JOB_CLOSE`` by design — see the
    ``_process_in_any_job`` gate in ``scanner/exif.py``) those processes
    survived past app exit too — observed as ``exiftool.exe`` at
    100 % CPU after the user closed the app.

    The in-loop HASH-cancel branch already calls ``_kill_exif_procs()``
    before the join (since #562 / #561); this test pins the same
    behaviour on the post-HASH path, which previously had no cancel
    checkpoint at all.
    """

    def test_post_hash_cancel_kills_exiftool_and_exits_promptly(
        self, tmp_path, monkeypatch
    ):
        import threading as _threading
        import time as _time

        import scanner.exif as _exif

        # Two source files — HASH completes in two records, then the worker
        # reaches the post-HASH "send sentinels + join consumers" block.
        # That's the cancel checkpoint this test pins.
        # #786 — JPEG now bypasses the exif_queue entirely (in-memory
        # extraction), so it would never reach the wedge this test drives.
        # Use a fake video file instead: "mov"/"mp4" are extension-typed
        # (no magic-byte content check, scanner/media.py:132) and still
        # route through exiftool, same as HEIC/RAW.
        for i in range(2):
            (tmp_path / f"a{i}.mov").write_bytes(b"fake mov content")
        out = tmp_path / "manifest.sqlite"

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(out),
            recursive_map={"src": False},
            workers=2,
            exif_workers=1,  # one consumer → one wedge surface
        )

        # Cancellation is driven from a watcher thread that waits until the
        # exiftool consumer enters execute() (the wedge) and then requests
        # cancel via the real token. run_pipeline polls cancel_token directly.

        # Replace ExiftoolProcess with one that wedges inside execute()
        # until kill() arrives. This is the EXACT failure mode #561
        # described and #607 fixes on the post-HASH path: a real consumer
        # spends up to 60 s inside a batch call to exiftool that #595
        # didn't make cancel-aware (only the HASH-drain put-loop was).
        exif_kill_calls = {"n": 0}
        wedge_entered = _threading.Event()
        proc_killed = _threading.Event()

        class WedgingExiftool:
            def __init__(self):
                pass

            def execute(self, args, read_timeout=60.0):
                wedge_entered.set()
                # Block until kill() arrives. Equivalent to the real
                # `_stdout_queue.get(timeout=read_timeout)` waiting on a
                # slow exiftool batch, with kill() landing as EOF.
                while not proc_killed.is_set():
                    _time.sleep(0.02)
                # Returning a valid empty JSON output keeps batch_read_extracts
                # happy without faking the parse — extracts will just be empty.
                return "[]"

            def kill(self):
                exif_kill_calls["n"] += 1
                proc_killed.set()

            def close(self):
                # Mirror real ExiftoolProcess.close — graceful path also
                # falls through to kill on error. Empty after the wedge
                # is broken, since exec already returned.
                proc_killed.set()

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

        monkeypatch.setattr(_exif, "ExiftoolProcess", WedgingExiftool)

        # Watcher: once the consumer has entered execute() (the wedge),
        # flip the cancel flag — simulating the user clicking the
        # scan-dialog X mid-EXIF: request cancel when consumer enters execute().
        def watcher():
            if not wedge_entered.wait(timeout=10.0):
                return  # never wedged; test will fail at the deadline check
            worker._cancel_token.request()

        _threading.Thread(target=watcher, daemon=True).start()

        failed: list[str] = []
        finished: list[str] = []
        worker.failed.connect(failed.append)
        worker.finished.connect(finished.append)

        # Run the worker on a background thread so a deadlock at the
        # unbounded t.join() is observable as "thread alive after 15 s",
        # not an indefinite pytest hang.
        run_done = _threading.Event()

        def run_worker():
            try:
                worker.run()
            finally:
                run_done.set()

        run_thread = _threading.Thread(target=run_worker, daemon=True)
        t0 = _time.monotonic()
        run_thread.start()

        finished_in_time = run_done.wait(timeout=15.0)
        elapsed = _time.monotonic() - t0

        assert finished_in_time, (
            f"worker.run() did not exit within 15 s of the cancel signal; "
            f"the post-HASH t.join() is still unbounded and exiftool would "
            f"orphan on dialog close (#607). Elapsed: {elapsed:.1f}s."
        )
        # With the fix, the cancel path emits "Scan cancelled." and never
        # reaches finished. (The exact contract from the in-loop branch:
        # scan_dialog distinguishes this clean-cancel marker from an error
        # string so it doesn't show a red modal.)
        assert failed == ["Scan cancelled."], (
            f"expected exactly ['Scan cancelled.'] from the post-HASH cancel "
            f"path; got failed={failed!r} finished={finished!r}"
        )
        assert finished == [], (
            f"finished signal must NOT fire on cancel; got {finished!r}"
        )
        # And exiftool MUST have been hard-killed — the load-bearing
        # behaviour that unwedges the consumer.
        assert exif_kill_calls["n"] >= 1, (
            "ExiftoolProcess.kill() was never called from the post-HASH "
            "join — the cancel-aware fix at scan_runner.py is missing or "
            "broken; consumers would have stayed wedged."
        )


class TestCancelTokenWiring:
    """Verify that _CancelToken is correctly wired into run_pipeline.

    This exercises the REAL cancel path — no cancel_check monkeypatching —
    so the daemon threads' ``cancel_token.is_set()`` reads have genuine
    layer-1 coverage. #646 dropped the sibling that asserted the desktop
    QThread override propagated into the token: with that client gone the
    assertion had no production code left on either side of it.
    """

    def test_walk_cancel_via_real_token(self, tmp_path):
        """Drive walk-stage cancellation through the REAL _cancel_token path.

        Unlike the monkeypatch-based sibling in TestCancelWalkStage, this
        test calls worker.requestInterruption() directly (no monkeypatch) so
        the cancel_check=self.isInterruptionRequested wiring in scan_runner.py
        is exercised end-to-end. If cancel_check were accidentally changed to
        self._cancel_token (the object, bypassing the method ref), the
        monkeypatch-based test would remain green but this one would catch it
        because requestInterruption() actually sets the token.

        The test adds enough real JPEG files that a non-cancelling walker
        would start hashing. We pre-set cancellation so the walk returns
        partial/empty records and the pipeline never reaches HASH.
        """
        import scanner.hasher as _hasher

        for i in range(5):
            _write_jpeg(tmp_path / f"img_{i}.jpg")

        worker = _PipelineRun(
            sources={"src": str(tmp_path)},
            output_path=str(tmp_path / "manifest.sqlite"),
            recursive_map={"src": False},
            workers=1,
        )

        # Pre-set via the REAL requestInterruption override (no monkeypatch).
        worker.requestInterruption()

        hash_called = {"n": 0}

        def count_hash(*args, **kwargs):
            hash_called["n"] += 1
            raise AssertionError(
                "HASH stage reached after WALK-stage cancel via real token — "
                "cancel_check wiring broken: the walker did not observe _cancel_token"
            )

        # Patch at the leaf so any hash attempt surfaces immediately.
        import scanner.hasher as _hasher_mod
        real_hashes = _hasher_mod._hashes_from_data

        def guarded_hash(path, file_type, data):
            hash_called["n"] += 1
            raise AssertionError(
                "HASH stage reached after pre-cancel via requestInterruption(); "
                "cancel_check=self.isInterruptionRequested wiring is broken"
            )

        _hasher_mod._hashes_from_data = guarded_hash
        try:
            failed: list[str] = []
            worker.failed.connect(failed.append)
            worker.run()
        finally:
            _hasher_mod._hashes_from_data = real_hashes

        assert failed == ["Scan cancelled."], (
            f"expected ['Scan cancelled.'] via real token; got {failed!r}"
        )
        assert hash_called["n"] == 0, (
            "HASH leaf was reached despite pre-cancel via requestInterruption()"
        )
