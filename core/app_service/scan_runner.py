"""The scan pipeline — run_pipeline().

Walk → hash → EXIF → classify → score → manifest.  A client supplies a
``ScanConfig``, a cancel token and a ``ScanProgressBus``; everything the
user sees during a scan is an event on that bus.  ``app/web/routes/scan.py``
is the one production caller today, fanning the events out over SSE.

This module must stay headless — it runs in the FastAPI process, which has
no display.  ``tests/test_scan_pipeline.py`` pins its behaviour.
"""
from __future__ import annotations

import queue
import time
from collections import deque
from collections.abc import Callable, Collection, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from core.app_service.cancel_token import _CancelToken, _SharedCancelFlag
from core.app_service.dtos import ScanConfig
from core.app_service.events import ScanProgressBus
from core.app_service.known_files import Memory as KnownFiles, Saver, recall
from core.app_service.thumbnail_handover import KeepThumbnail, hand_over_thumbnails
from core.app_service.two_shots_pass import Memory, find_two_shots, open_questions
from core.app_service.video_pass import LookCache, SameVideos, find_same_videos, videos_to_compare
from scanner.grey_store import GreyBytes, GreySigStore, StoredGreySig
from scanner.thumb_store import ThumbBytes, ThumbStore

if TYPE_CHECKING:
    from scanner.dedup import HashResult
    from scanner.media_extract import MediaExtract

KeepFacts = Callable[["list[HashResult]", "dict[Path, MediaExtract]", SameVideos | None], None]

# ---------------------------------------------------------------------------
# Stage name constants (mirrored from scan_worker.py — kept in sync manually;
# the T6 probe asserts no Qt call sites in this file).
# ---------------------------------------------------------------------------
_UNPROVEN = (
    "{:,} file(s) look the same as a kept file but are not proven to be; they stay for you to decide."
)

STAGE_WALK = "WALK"
STAGE_HASH = "HASH"
STAGE_EXIFTOOL = "EXIFTOOL"
STAGE_VIDEO = "VIDEO"
STAGE_CLASSIFY = "CLASSIFY"
STAGE_SCORE = "SCORE"
STAGE_SIMILARITY = "SIMILARITY"
STAGE_TWO_SHOTS = "TWO_SHOTS"
STAGE_WRITE = "WRITE"

# Throughput / throttle constants — same values as scan_worker.py.
_THROUGHPUT_WINDOW_SECONDS = 5.0
_STAGE_EMIT_INTERVAL_SECONDS = 1.0

# Hash-pool calibration sample sizing (#486-PR3).
_CALIBRATION_SAMPLE = 96
_CALIBRATION_MIN = 24

# Required keys for a valid hash-pool calibration cache entry.
_RATE_KEYS = ("thread_per_file", "process_per_file", "spawn")

# Files in one exiftool request. The queue in front of exiftool holds two requests
# per worker, so a slow exiftool holds back the readers instead of filling memory.
_EXIF_BATCH_FILES = 500


def _backfill_camera(results, extracts) -> None:
    """GROUPING 20 and 23: copy each extract's camera and sub-seconds onto its result,
    for the burst edges and for telling two shots apart. The scan already read the
    tags; no file is opened again."""
    for r in results:
        extract = extracts.get(r.record.path)
        if extract is not None and r.camera is None:
            r.camera, r.subsec = extract.camera, extract.subsec_time_original


def _backfill_content_identifier(results, extracts) -> None:
    """GROUPING 10 (G3): copy each extract's Apple ContentIdentifier onto its
    result. An existing value is kept, and a result with no extract is skipped.
    A missing identity stays None, so no ``""`` ever pairs two files."""
    for r in results:
        extract = extracts.get(r.record.path)
        if extract is None or r.content_identifier is not None:
            continue
        r.content_identifier = extract.content_identifier


# ---------------------------------------------------------------------------
# Hash-pool calibration helpers — single source of truth (scan_worker.py
# re-exports these for backward-compat with scan_dialog and test imports).
# ---------------------------------------------------------------------------


# How long a cancel can wait for the loop that collects hash results.
_CANCEL_POLL_S = 0.1


def _done_until_cancelled(futures, cancelled):
    """Yield each future once it is done; stop within ``_CANCEL_POLL_S`` of a
    cancel. ``as_completed`` would wait for the next file to finish first, which
    is minutes when every worker reads a large video (#1036)."""
    done: queue.SimpleQueue = queue.SimpleQueue()
    for fut in futures:
        fut.add_done_callback(done.put)
    for _ in range(len(futures)):
        while True:
            if cancelled():
                return
            try:
                fut = done.get(timeout=_CANCEL_POLL_S)
                break
            except queue.Empty:
                continue
        yield fut


def _hash_batch(pool, batch: list, cancelled) -> float:
    """Hash ``batch`` on ``pool`` and return the seconds it took.

    Takes back what has not started, by itself: ``shutdown(cancel_futures=True)``
    does nothing when the pool object is gone before its thread wakes up."""
    from scanner.hasher import run_hash_for_record

    start = time.perf_counter()
    futures = [pool.submit(run_hash_for_record, i, r) for i, r in enumerate(batch)]
    try:
        for fut in _done_until_cancelled(futures, cancelled):
            fut.result()
    finally:
        for fut in futures:
            fut.cancel()
    return time.perf_counter() - start


def _time_hash_executor(
    executor_cls, sample: list, max_workers: int, cancel_token: _CancelToken | None = None
) -> float:
    """Hash ``sample`` through one executor and return the elapsed seconds.

    Results are discarded — this measures only wall-clock for the
    ``hash_pool="auto"`` calibration. Kept module-level (not a closure over
    pipeline state) so it stays trivially unit-testable and picklable-safe.
    """
    from scanner.hasher import init_hash_worker

    cancel = cancel_token or _CancelToken()
    start = time.perf_counter()
    pool = executor_cls(max_workers=max_workers, initializer=init_hash_worker, initargs=(cancel,))
    try:
        _hash_batch(pool, sample, cancel)
    finally:  # after a cancel, do not wait for the photos being read
        pool.shutdown(wait=not cancel(), cancel_futures=True)
    return time.perf_counter() - start


def _profile_process_pool(
    executor_cls, sample: list, max_workers: int, cancel_token: _CancelToken | None = None
) -> tuple[float, float]:
    """Return ``(spawn_seconds, per_file_seconds)`` for the process executor.

    Times two halves of ``sample`` on ONE pool: the first (cold) pass pays
    the one-time worker spawn + per-worker module re-import; the second
    (warm) pass is steady-state. Subtracting the warm per-file rate from the
    cold pass isolates the fixed spawn cost, so the caller can project both
    executors to the *real* file count rather than charging process's
    one-time startup against a tiny sample (which under-credits it on large
    scans — the bias #498's flat timing had).
    """
    from scanner.hasher import init_hash_worker

    cancel = cancel_token or _CancelToken()
    stop_reads = _SharedCancelFlag()  # the token does not reach another process
    half = max(1, len(sample) // 2)
    cold, warm = sample[:half], sample[half:] or sample[:half]

    pool = executor_cls(
        max_workers=max_workers, initializer=init_hash_worker, initargs=(stop_reads,)
    )
    try:
        cold_s = _hash_batch(pool, cold, cancel)  # cold: pays pool spawn + module imports
        warm_s = _hash_batch(pool, warm, cancel)  # warm: steady-state, workers already up
    finally:
        stop_reads.set()
        pool.shutdown(wait=not cancel(), cancel_futures=True)

    per_file = warm_s / len(warm)
    # Clamp at 0: on a fast warm pass the cold pass can measure marginally
    # cheaper per-file (scheduler warmup noise), which would otherwise yield
    # a spurious negative spawn estimate.
    spawn = max(0.0, cold_s - per_file * len(cold))
    return spawn, per_file


def _stratified_sample(records: list, n: int) -> list:
    """#548 — draw up to ``n`` records spread across physical devices.

    ``records`` is a source-order concatenation, so a naive ``records[:n]``
    slice samples only the first device (e.g. all D: files) and the
    thread-vs-process calibration then measures the slowest device alone.
    Round-robin across ``device_key`` buckets (in source-iteration order so
    the sample stays deterministic) so the pick is fair on a mixed scan.

    With a single device this returns ``records[:n]`` exactly — the common
    case is unchanged.
    """
    from collections import OrderedDict

    from scanner.workers import device_key

    buckets: "OrderedDict[str, list]" = OrderedDict()
    for r in records:
        # FileRecord exposes ``.path``; tolerate plain values (e.g. the
        # synthetic int lists the calibration unit tests pass) by keying
        # off the value itself — they all collapse into one bucket so the
        # function degrades to the records[:n] single-device path.
        key = device_key(getattr(r, "path", r))
        buckets.setdefault(key, []).append(r)
    if len(buckets) <= 1:
        return records[:n]
    sample: list = []
    cursors = {dev: 0 for dev in buckets}
    while len(sample) < n:
        progressed = False
        for dev, items in buckets.items():
            if len(sample) >= n:
                break
            cur = cursors[dev]
            if cur < len(items):
                sample.append(items[cur])
                cursors[dev] = cur + 1
                progressed = True
        if not progressed:
            break
    return sample


def _valid_hash_pool_rates(rates) -> bool:
    """True iff ``rates`` is a usable cached calibration.

    ``settings.json`` is hand-editable, so a corrupt or partial
    ``scan.hash_pool_cache`` entry must be treated as a cache miss
    (re-measure) rather than crashing the scan with a ``KeyError`` —
    boundary validation per the project's input-at-boundaries rule.
    """
    return isinstance(rates, dict) and all(
        isinstance(rates.get(k), (int, float)) for k in _RATE_KEYS
    )


def hash_pool_fingerprint(
    sources: dict, recursive_map: dict | None, cpu_count: int
) -> str:
    """Stable key for the hash-pool calibration cache (#486-PR3b).

    Captures what makes the thread-vs-process decision vary: the machine
    (``cpu_count`` — the main determinant of the GIL-escape benefit) and the
    source set (folder paths + recursive flags — the dataset shape). A new
    machine or a different folder set yields a different key → cache miss →
    re-measure. Returns a short hex digest so it stays a tidy settings key.

    #526 — also folds in the hash-recipe and grouping-strategy version tokens
    (``scanner.hasher.HASH_RECIPE_VERSION`` /
    ``scanner.dedup.GROUPING_STRATEGY_VERSION``). The cache entry holds the
    hash thread/process rates, so a change to either recipe must invalidate
    it — otherwise a cached calibration measured under an old recipe would
    mis-project. Bumping
    either constant changes every fingerprint → universal cache miss →
    re-measure under the new recipe. (Closes the #517 breadcrumb: pre-#526 the
    key had no recipe component, so dHash being added to the 7-tuple never
    invalidated the cache.)
    """
    import hashlib

    from scanner.dedup import GROUPING_STRATEGY_VERSION
    from scanner.hasher import HASH_RECIPE_VERSION

    rec = recursive_map or {}
    parts = sorted(
        (str(path), bool(rec.get(label))) for label, path in (sources or {}).items()
    )
    canonical = repr(
        (int(cpu_count), parts, HASH_RECIPE_VERSION, GROUPING_STRATEGY_VERSION)
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def store_hash_pool_rates(settings, fingerprint: str, rates: dict) -> None:
    """Persist a fresh calibration into ``scan.hash_pool_cache`` (#486-PR3b).

    Kept a plain function (not a dialog method) so the cache round-trip is
    unit-testable against a real ``JsonSettings`` without constructing a Qt
    dialog. ``settings`` is any object exposing ``get``/``set``/``save``.
    """
    cache = settings.get("scan.hash_pool_cache", {}) or {}
    cache[fingerprint] = rates
    settings.set("scan.hash_pool_cache", cache)
    settings.save()


def _assign_process_pool_to_kill_job(pool) -> int:
    """#549(a) — register a ``ProcessPoolExecutor``'s worker processes with the
    #460 ``KILL_ON_JOB_CLOSE`` job so an ungraceful parent exit (crash / Task
    Manager force-kill) reaps them too — the same guard exiftool already gets.
    Returns the number of workers assigned (0 = no-op).

    Process-mode hash workers read the source disks directly; without this a
    force-kill of the app orphans them mid-read and they keep spinning the disk
    after the user has "exited" (verified #549). The parent does the assignment
    (it holds the sole job handle, so the kill-on-last-handle-close semantics
    stay correct — identical to exiftool's).

    Best-effort + fail-open: off Windows, without pywin32, or if the pool's
    worker set isn't introspectable, this is a no-op and the pre-#549
    orphan-on-hard-exit behaviour applies (no worse than before). ``_processes``
    is a CPython implementation detail — read defensively via ``getattr`` so a
    future stdlib change degrades to the no-op rather than raising.
    """
    from scanner.exif import assign_pid_to_kill_job

    procs = getattr(pool, "_processes", None)
    if not procs:
        return 0
    assigned = 0
    for proc in list(procs.values()):
        pid = getattr(proc, "pid", None)
        if pid is not None and assign_pid_to_kill_job(pid):
            assigned += 1
    return assigned


# ---------------------------------------------------------------------------
# _StageTracker — worker-side throughput accumulator + per-second emit throttle.
# ---------------------------------------------------------------------------

class _StageTracker:
    """Worker-side throughput accumulator + per-second emit throttle.

    One instance per stage. Records ``(timestamp, completed_count)`` samples
    in a deque trimmed to the last :data:`_THROUGHPUT_WINDOW_SECONDS` on every
    update, then reports throughput as
    ``(latest_completed - oldest_completed) / (latest_ts - oldest_ts)`` —
    zero when the deque collapses to a single sample or the dt is too small.

    ``should_emit()`` returns True only on (a) the first call for a stage,
    (b) the boundary (completed == total), or (c) when
    ≥ ``_STAGE_EMIT_INTERVAL_SECONDS`` has elapsed since the last emit.
    """

    def __init__(self, stage_name: str) -> None:
        self.stage_name = stage_name
        self._samples: deque[tuple[float, int]] = deque()
        self._last_emit_at: float = 0.0
        self._first_emit_done = False

    def record(self, completed: int) -> None:
        now = time.monotonic()
        self._samples.append((now, completed))
        cutoff = now - _THROUGHPUT_WINDOW_SECONDS
        while len(self._samples) > 1 and self._samples[0][0] < cutoff:
            self._samples.popleft()

    def throughput(self) -> float:
        if len(self._samples) < 2:
            return 0.0
        t0, c0 = self._samples[0]
        t1, c1 = self._samples[-1]
        dt = t1 - t0
        if dt < 0.1:
            return 0.0
        return max(0.0, (c1 - c0) / dt)

    def should_emit(self, completed: int, total: int) -> bool:
        now = time.monotonic()
        if not self._first_emit_done:
            self._first_emit_done = True
            self._last_emit_at = now
            return True
        if total > 0 and completed >= total:
            self._last_emit_at = now
            return True
        if now - self._last_emit_at >= _STAGE_EMIT_INTERVAL_SECONDS:
            self._last_emit_at = now
            return True
        return False


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _emit_stage(
    bus: ScanProgressBus,
    tracker: _StageTracker,
    completed: int,
    total: int,
    *,
    force: bool = False,
) -> None:
    """#424 — emit a stage_progress event with throttling.

    ``force`` bypasses the per-second throttle for stage boundaries
    (start / end) where the receiver must update the label even if
    the throttle hasn't elapsed.
    """
    tracker.record(completed)
    if force or tracker.should_emit(completed, total):
        bus.stage(tracker.stage_name, completed, total, tracker.throughput())


def _calibrate_hash_pool(
    bus: ScanProgressBus,
    config: ScanConfig,
    records: list,
    thread_cls,
    process_cls,
    cancel_token: _CancelToken | None = None,
) -> str:
    """Resolve ``hash_pool='auto'`` to 'thread' or 'process'.

    Mirrors ScanWorker._calibrate_hash_pool exactly, with ``self`` refs
    replaced by ``bus`` / ``config``.
    """
    from scanner.workers import device_key, is_remote_drive

    device_keys = {device_key(getattr(r, "path", r)) for r in records}
    if len(device_keys) >= 2 and any(
        is_remote_drive(dk) for dk in device_keys if dk
    ):
        bus.log(
            "  Multi-device + NAS scan → process pool"
            " (GIL escape on shared compute > per-device thread I/O overlap; #609)"
        )
        return "process"

    n = len(records)
    rates = config.hash_pool_rates
    if not _valid_hash_pool_rates(rates):
        # #548 — stratify the sample across devices so the thread-vs-
        # process pick is measured fairly on a mixed scan instead of on
        # the first (source-order) device alone.
        sample = _stratified_sample(records, _CALIBRATION_SAMPLE)
        if len(sample) < _CALIBRATION_MIN:
            bus.log(
                f"  Hash-pool calibration skipped ({len(sample)} files;"
                f" need ≥{_CALIBRATION_MIN}) → pool=thread"
            )
            return "thread"
        bus.log(f"  Calibrating hash pool on {len(sample)} files…")
        # Times of a cut-short run are wrong and must not be saved, and the next
        # step must not start. The caller's hash loop ends the scan.
        cancelled = cancel_token or _CancelToken()
        thread_s = _time_hash_executor(thread_cls, sample, config.workers, cancelled)
        if cancelled():
            return "thread"
        spawn_s, process_per_file = _profile_process_pool(
            process_cls, sample, config.workers, cancelled
        )
        if cancelled():
            return "thread"
        rates = {
            "thread_per_file": thread_s / len(sample),
            "process_per_file": process_per_file,
            "spawn": spawn_s,
        }
        bus.hash_pool_measured(rates)
    else:
        bus.log("  Using cached hash-pool calibration (fingerprint match)…")
    thread_proj = rates["thread_per_file"] * n
    process_proj = rates["spawn"] + rates["process_per_file"] * n
    winner = "process" if process_proj < thread_proj else "thread"
    bus.log(
        f"  Hash-pool calibration → projected to {n:,}:"
        f" thread≈{thread_proj:.1f}s process≈{process_proj:.1f}s"
        f" (spawn {rates['spawn'] * 1000:.0f}ms +"
        f" {rates['process_per_file'] * 1000:.1f}ms/file) → pool={winner}"
    )
    return winner


# ---------------------------------------------------------------------------
# GROUPING 11 — the grey signature spill (scanner/grey_store.py)
# ---------------------------------------------------------------------------

# Seam: every scan gets its own store from this factory. Tests monkeypatch it
# to capture the store and assert its temporary file is gone after the scan.
_new_grey_store = GreySigStore


def _spill_grey(outcome, store: GreySigStore) -> None:
    """Move an outcome's in-memory grey signature into ``store``.

    Parent process only, once per file. Never raises: ``Future`` callbacks
    swallow exceptions, and a failed write leaves ``grey128`` None, which
    makes the file "pixel check unavailable", never EXACT.
    """
    grey = getattr(outcome, "grey128", None)
    if not isinstance(grey, GreyBytes):
        return
    try:
        outcome.grey128 = StoredGreySig(store, store.put(grey.bytes()))
    except (OSError, ValueError, RuntimeError):
        outcome.grey128 = None


# Seam, as above: every scan gets its own thumbnail store.
_new_thumb_store = ThumbStore


def _spill_thumb(outcome, store: ThumbStore) -> None:
    """Move an outcome's in-memory review thumbnail into ``store``.

    Same contract as :func:`_spill_grey`. A failed write leaves ``thumb``
    None, which costs the file its similarity number and nothing else.
    """
    thumb = getattr(outcome, "thumb", None)
    if not isinstance(thumb, ThumbBytes):
        return
    try:
        outcome.thumb = store.put(thumb.bytes())
    except (OSError, RuntimeError):
        outcome.thumb = None


def _spill_future(fut, store: GreySigStore, thumbs: ThumbStore) -> None:
    """Process-pool done-callback: spill a finished hash future's signature
    and thumbnail."""
    if fut.cancelled() or fut.exception() is not None:
        return
    _spill_grey(fut.result()[1], store)
    _spill_thumb(fut.result()[1], thumbs)


def _report_grey_failures(bus: ScanProgressBus, count: int, what: str) -> None:
    """Log one WARNING line when the grey store failed ``count`` times."""
    if count:
        bus.log(
            f"  WARNING: {count:,} pixel signature(s) {what}; those files get"
            " 'pixel check unavailable'"
        )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run_pipeline(
    config: ScanConfig,
    cancel_token: _CancelToken,
    bus: ScanProgressBus,
    keep_thumbnail: KeepThumbnail | None = None,
    keep_facts: KeepFacts | None = None,
    shot_answers: Memory | None = None,
    known_files: KnownFiles | None = None,
    look_cache: LookCache | None = None,
) -> None:
    """Run the full scan pipeline — Qt-free.

    All progress and lifecycle events are dispatched through ``bus``.
    The pipeline exits (returns) when it succeeds, fails, or is cancelled;
    it calls ``bus.failed("Scan cancelled.")`` on clean cancel.

    ``cancel_token`` is polled cooperatively at every stage boundary and
    inside every hot loop.  Callers cancel by calling
    ``cancel_token.request()``.

    ``keep_thumbnail`` receives the review thumbnail of every grouped picture
    (:mod:`core.app_service.thumbnail_handover`); without it they are dropped
    with the scan's temporary file.

    ``keep_facts`` receives what the scan learned about every file, before anything
    is decided. Only ``scripts/scan_replay.py`` passes it.

    ``known_files`` is what earlier scans read of each file. It is used, unless the config
    asks to read every file, and it gets what this scan reads, also when it is cancelled.

    ``look_cache`` keeps what the videos look like for the next scan; without it, every
    scan reads them again.

    GROUPING 11: this wrapper owns the scan-local grey signature store and
    the thumbnail store, and deletes their temporary files on every exit path.
    """
    grey_store = _new_grey_store()
    thumb_store = _new_thumb_store()
    extracts: dict[Path, MediaExtract] = {}
    saver = Saver(known_files, extracts) if known_files is not None else None
    try:
        try:
            _run_pipeline(
                config, cancel_token, bus, grey_store, thumb_store, keep_thumbnail, keep_facts, shot_answers,
                extracts, saver, look_cache,
            )
        finally:
            if saver is not None:
                saver.save()
    finally:
        grey_store.close_and_delete()
        thumb_store.close_and_delete()


def _run_pipeline(
    config: ScanConfig,
    cancel_token: _CancelToken,
    bus: ScanProgressBus,
    grey_store: GreySigStore,
    thumb_store: ThumbStore,
    keep_thumbnail: KeepThumbnail | None = None,
    keep_facts: KeepFacts | None = None,
    shot_answers: Memory | None = None,
    extracts: dict[Path, MediaExtract] | None = None,
    saver: Saver | None = None,
    look_cache: LookCache | None = None,
) -> None:
    """The pipeline body; ``run_pipeline`` owns the lifetime of ``grey_store``
    and ``thumb_store``."""
    import threading
    from concurrent.futures import (
        ProcessPoolExecutor,
        ThreadPoolExecutor,
        as_completed,
    )
    from collections import OrderedDict
    from scanner.repeats import without_repeats
    from scanner.walker import scan_sources
    from scanner.hasher import (
        HashFailure,
        init_hash_worker,
        run_hash_for_record,
        read_for_record,
        compute_from_bytes,
    )
    import os
    from scanner.exif import (
        ExiftoolBatchTimeout,
        ExiftoolProcess,
        batch_read_extracts,
        extracts_from_records,
    )
    from scanner.media_extract import MediaExtract
    from scanner.workers import device_key, hash_workers_for_root
    from scanner.autotune import (
        ReadKneeRamp,
        _RAMP_MIN_SCAN_FILES,
        _valid_read_knee,
    )
    from scanner.byte_budget import default_budget_bytes, per_device_budgets

    # #425 — was "no files will be moved or deleted"; reworded to
    # match scan_dialog.notice and stop implying a file operation
    # the read-only scan never performs.
    bus.log("Read-only scan — no files on disk are changed.")
    bus.log("")

    # --- 1. Walk sources ---
    # #448 — WALK reports a running per-file count via an
    # indeterminate bar (``total=0``); the counter advances live
    # through the walker's ``progress_callback`` hook so a
    # single-source NAS scan no longer sits silent for minutes.
    #
    # #452 — when more than one source is configured, walks run
    # in parallel via a ``ThreadPoolExecutor`` so each source
    # saturates its own SMB / disk pipe independently. The
    # walker is read-only so there's no shared mutable state to
    # protect on the walker side; the only cross-thread
    # contention is the shared file counter, which is guarded
    # by a small lock. Order-stability of ``records`` is
    # preserved by collecting per-source-label results into a
    # dict and concatenating in source-iteration order at the
    # end, not by appending as walks complete.
    bus.log(f"Scanning {len(config.sources)} source(s)…")
    records: list = []
    walk_tracker = _StageTracker(STAGE_WALK)
    walk_files_seen = 0
    walk_counter_lock = threading.Lock()
    _emit_stage(bus, walk_tracker, 0, 0, force=True)

    def _on_walk_file_seen() -> None:
        nonlocal walk_files_seen
        with walk_counter_lock:
            walk_files_seen += 1
            snapshot = walk_files_seen
        # The tracker's should_emit throttles to 1Hz so a million
        # rglob hits on a fast SSD don't spam the event bus.
        _emit_stage(bus, walk_tracker, snapshot, 0)

    def _walk_one_source(label: str, root) -> tuple:
        mode = "flat" if config.recursive_map.get(label) is False else "recursive"
        bus.log(f"  Walking {label} ({mode}): {root} …")
        # #491 — pass the cancel token's callable straight through
        # as the walker's cancel-check. A title-bar X / Cancel during
        # the WALK stage now lands within one rglob tick instead of
        # waiting for ``rglob`` to exhaust.
        partial = scan_sources(
            {label: root},
            limit=config.limit,
            recursive_map={label: config.recursive_map.get(label, True)},
            progress_callback=_on_walk_file_seen,
            cancel_check=cancel_token,
        )
        bus.log(f"  → {len(partial):,} files")
        return label, partial

    if len(config.sources) > 1:
        # Parallel branch — one thread per source, capped to the
        # source count so a 100-source pathological case doesn't
        # spawn 100 threads.
        partials: dict[str, list] = {}
        with ThreadPoolExecutor(max_workers=len(config.sources)) as pool:
            futures = {
                pool.submit(_walk_one_source, label, root): label
                for label, root in config.sources.items()
            }
            for future in as_completed(futures):
                label, partial = future.result()
                partials[label] = partial
        for label in config.sources:
            records.extend(partials.get(label, []))
    else:
        for label, root in config.sources.items():
            _, partial = _walk_one_source(label, root)
            records.extend(partial)

    # Force a final emit so the stage bar reflects the true count
    # when scan_sources finishes faster than the 1Hz throttle.
    _emit_stage(bus, walk_tracker, walk_files_seen, 0, force=True)
    bus.log(f"  Total: {len(records):,} media files")

    # #491 — gate-out after WALK if the user cancelled.
    if cancel_token():
        logger.warning("Scan cancelled by user during walk")
        bus.failed("Scan cancelled.")
        return

    if not records:
        bus.log("Done. No media files found — nothing to scan.")
        bus.completed_empty()
        return

    # --- 1.5: what an earlier scan read of the files that have not changed since ---
    found_records, known, unread = records, {}, []
    if saver is not None and not config.read_every_file:
        bus.log("Looking which files have changed since they were last read…")
        recalled = recall(records, saver.memory, grey_store, thumb_store, cancel_token)
        known, unread = recalled.results, recalled.not_sure
        extracts.update(recalled.extracts)
        records = [record for at, record in enumerate(found_records) if at not in known]
        if known:
            bus.log(
                f"{len(known):,} files have not changed since they were last read;"
                f" {len(records):,} are new or changed and are read now."
            )

    # --- 2 + 3. Hash + EXIF (pipelined / overlapping) ---
    import queue as _queue

    chunk_size = _EXIF_BATCH_FILES
    skipped: list[tuple] = []  # (path, exc type, exc msg)

    # #561 — live ExiftoolProcess instances owned by the consumer threads.
    exif_procs: list = []
    exif_procs_lock = threading.Lock()

    def _kill_exif_procs() -> None:
        """#561 — hard-kill every live exiftool so a consumer wedged in a
        batch unblocks immediately (its execute() hits EOF and returns),
        letting the cancel join complete fast and leaving no orphan."""
        with exif_procs_lock:
            for _p in exif_procs:
                _p.kill()

    # #566 — bounded read→compute queue for the thread branch HASH stage.
    _HASH_QUEUE_MAXSIZE = 128
    hash_in_q: _queue.Queue = _queue.Queue(maxsize=_HASH_QUEUE_MAXSIZE)

    def _drain_queue_nowait(q: _queue.Queue) -> None:
        """Empty a queue without blocking (swallows ``queue.Empty``)."""
        while True:
            try:
                q.get_nowait()
            except _queue.Empty:
                break

    # #564 — bound the exif_queue so hash-stage producers can't grow it
    # unboundedly in RAM while a slow exiftool consumer falls behind.
    _EXIF_QUEUE_MAXSIZE = 2 * chunk_size * config.exif_workers
    exif_queue: _queue.Queue = _queue.Queue(maxsize=_EXIF_QUEUE_MAXSIZE)
    exif_tracker = _StageTracker(STAGE_EXIFTOOL)
    exif_done = [0]
    exif_total = [0]  # grows as hash threads enqueue eligible records
    exif_done_lock = threading.Lock()
    exif_total_lock = threading.Lock()
    exif_wedges = [0]  # wedged-exiftool rotations this scan (guarded by exif_done_lock)
    exiftool_missing = [False]

    def _route_outcome(record, outcome):
        """Route one compute outcome into the shared dispatch state.

        #486-PR2 — extracted so both executor paths share ONE routing
        implementation.  #564 — the exif_queue put is cancel-safe via a
        cooperative bounded-put loop.  #594 — also watches cancel_token
        so a dialog-close can't wedge the parent drain thread here.

        #786 — formats with in-memory scoring signals (``HashResult.
        inmemory_signals`` set, currently JPEG only) skip the exiftool
        queue entirely: their MediaExtract is written straight into
        ``extracts`` here instead. A JPEG Live still's ContentIdentifier is
        part of those signals (parsed from its Apple MakerNote), so no JPEG
        needs exiftool to pair. This runs in the single thread that
        drains ``out_q`` (same as the ``skipped.append`` above), so the
        plain dict write needs no lock — mirrors ``_flush_exif_batch``'s
        writes to the same dict from the exif consumer thread(s); the two
        never touch the same key (disjoint file sets).
        """
        if isinstance(outcome, HashFailure):
            skipped.append((record.path, outcome.exc_type, outcome.exc_msg))
            return None
        if outcome is None:
            return None
        if record.file_type != "skip":
            if getattr(outcome, "inmemory_signals", None) is not None:
                extracts[record.path] = outcome.to_media_extract()
                return outcome
            # #564 — cooperative bounded put.
            # #594 — ALSO break on cancel_token so a dialog-close unblocks
            # the parent before the teardown branch can reach it.
            while not cancel_token():
                try:
                    exif_queue.put(outcome, timeout=0.05)
                    break
                except _queue.Full:
                    pass
            with exif_total_lock:
                exif_total[0] += 1
        return outcome

    def _advance_exif_progress(n: int) -> None:
        with exif_done_lock:
            exif_done[0] += n
            done_snapshot = exif_done[0]
        with exif_total_lock:
            total_snapshot = exif_total[0]
        _emit_stage(bus, exif_tracker, done_snapshot, total_snapshot)

    def _flush_exif_batch(batch: list, et: "ExiftoolProcess") -> None:
        paths = [r.record.path for r in batch]
        chunk_extracts = batch_read_extracts(paths, et, chunk_size=chunk_size)
        extracts.update(chunk_extracts)
        _advance_exif_progress(len(batch))

    def _record_exif_missing(batch: list, reason: str) -> None:
        """Give every path of a failed batch a signal-less MediaExtract so its
        row still reaches the manifest, then advance progress past it."""
        extracts.update(
            {
                r.record.path: MediaExtract(
                    path=r.record.path,
                    extracted_by={"exiftool"},
                    extraction_errors=[reason],
                )
                for r in batch
            }
        )
        _advance_exif_progress(len(batch))

    def _rotate_exif(holder: list) -> bool:
        """Replace the wedged exiftool in ``holder[0]`` with a fresh one and
        swap it into ``exif_procs``. Returns False (``holder[0]`` -> None) when
        a fresh process cannot start; the caller then drains without work."""
        old = holder[0]
        _exit_exif(old)
        with exif_procs_lock:
            if old in exif_procs:
                exif_procs.remove(old)
        if cancel_token():  # cancelled: never start a process nothing will kill
            holder[0] = None
            return False
        try:
            fresh = ExiftoolProcess()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.error(
                "exiftool could not be restarted ({}); EXIF is skipped for the"
                " rest of this consumer",
                exc,
            )
            holder[0] = None
            return False
        with exif_procs_lock:
            exif_procs.append(fresh)
        # Re-check after registering: a cancel whose kill sweep ran before the
        # append must still not leave this process running (#561).
        if cancel_token():
            _exit_exif(fresh)
            with exif_procs_lock:
                exif_procs.remove(fresh)
            holder[0] = None
            return False
        fresh.__enter__()  # what ``with proc as et`` did; registered first (#561)
        holder[0] = fresh
        return True

    def _exit_exif(proc) -> None:
        """Close via the context-manager protocol, as ``with proc`` would."""
        proc.__exit__(None, None, None)

    def _short_exif_reason(prefix: str, exc: BaseException) -> str:
        detail = str(exc).strip() or type(exc).__name__
        return f"{prefix}: {detail[:160]}"

    def _flush_exif_batch_safe(batch: list, holder: list) -> None:
        """Flush one batch without letting a wedged exiftool kill the consumer.

        A wedge costs exactly one file: see ``_resume_exif_batch``. One
        progress line per flushed batch follows. Producers never block on a
        full ``exif_queue`` because the consumer keeps draining.
        """
        _resume_exif_batch(batch, holder)
        _log_exif_progress()

    def _log_exif_progress() -> None:
        with exif_done_lock:
            done = exif_done[0]
        with exif_total_lock:
            total = exif_total[0]
        bus.log(f"  EXIF {done:,} read ({total:,} queued)")

    def _resume_exif_batch(batch: list, holder: list) -> None:
        """Flush ``batch``, resuming after each wedged file on a fresh process.

        A wedge on file i (``ExiftoolBatchTimeout``) banks files before i,
        records file i exif-missing, rotates once, and resumes with the files
        after i in the SAME batch. A timeout that names no file is treated like
        any other failure: the rest of the batch is recorded as
        exif-missing and the process rotates. Once cancelled, nothing is flushed.
        """
        pending = batch
        while pending:
            if cancel_token():
                _record_exif_missing(pending, "exiftool cancelled")
                _exit_exif(holder[0])
                holder[0] = None
                return
            try:
                _flush_exif_batch(pending, holder[0])
                return
            except ExiftoolBatchTimeout as exc:
                pending = _resume_after_wedge(exc, pending, holder)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.error(
                    "exiftool batch of {} files failed ({}); recording as exif-missing",
                    len(pending),
                    exc,
                )
                _record_exif_missing(pending, _short_exif_reason("exiftool error", exc))
                _rotate_exif(holder)
                return

    def _resume_after_wedge(exc: ExiftoolBatchTimeout, pending: list, holder: list) -> list:
        """Bank the files read before the wedge, record the wedged file as
        exif-missing, rotate, and return the files still to read. Returns an
        empty list when the replacement cannot start (nothing can run then)."""
        n_done = len(exc.completed_paths)
        if n_done:
            extracts.update(extracts_from_records(exc.completed_paths, exc.completed))
            _advance_exif_progress(n_done)
        failed, rest = pending[n_done], pending[n_done + 1:]
        name = os.path.basename(str(exc.failed_path))
        with exif_done_lock:
            exif_wedges[0] += 1
        bus.log(
            f"  exiftool wedged reading {name}; rotating and resuming with"
            f" {len(rest):,} files"
        )
        _record_exif_missing([failed], _short_exif_reason(f"exiftool wedged reading {name}", exc))
        if not _rotate_exif(holder):
            stop = "exiftool cancelled" if cancel_token() else "exiftool could not be restarted after a wedge"
            _record_exif_missing(rest, stop)
            return []
        return rest


    def _drain_exif_queue() -> None:
        """Discard items until the sentinel or cancel, so producers never block."""
        while True:
            try:
                item = exif_queue.get(timeout=0.5)
            except _queue.Empty:
                if cancel_token.is_set():
                    return
                continue
            if item is None:
                return

    def _run_exif_loop(holder: list, sentinel_seen: list) -> None:
        batch: list = []
        while True:
            try:
                item = exif_queue.get(timeout=0.5)
            except _queue.Empty:
                if cancel_token.is_set():
                    return
                continue
            if item is None:
                sentinel_seen[0] = True  # set before the final flush can raise
                if batch:
                    _flush_exif_batch_safe(batch, holder)
                return
            batch.append(item)
            if len(batch) >= chunk_size:
                _flush_exif_batch_safe(batch, holder)
                batch = []
                if holder[0] is None:  # replacement exiftool could not start
                    _drain_exif_queue()
                    return

    def _exif_consumer() -> None:
        """Drain ``exif_queue`` into 500-batches fed to one ExiftoolProcess.
        Sentinel = ``None``.  Exits early on cancel_token.

        Never exits while producers may still enqueue: a wedged exiftool is
        rotated (``_flush_exif_batch_safe``). Only the sentinel, cancel, or a
        replacement that cannot start (drain-and-discard) end the loop.
        """
        try:
            proc = ExiftoolProcess()
        except OSError as exc:
            if isinstance(exc, FileNotFoundError):
                exiftool_missing[0] = True
            else:
                logger.error("exiftool could not be started ({}); EXIF skipped", exc)
            _drain_exif_queue()
            return
        # #561 — register so the HASH-cancel branch can kill this exiftool.
        with exif_procs_lock:
            exif_procs.append(proc)
        holder: list = [proc]
        sentinel_seen = [False]
        try:
            proc.__enter__()  # what ``with proc as et`` did; registered first (#561)
            _run_exif_loop(holder, sentinel_seen)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.exception("exiftool consumer crashed: {}", exc)
            if not sentinel_seen[0]:  # after the sentinel nobody else will send one
                _drain_exif_queue()
        finally:
            if holder[0] is not None:
                _exit_exif(holder[0])

    # #486-PR3 — resolve "auto" to thread|process.
    resolved_pool = config.hash_pool
    if resolved_pool == "auto" and not records:
        resolved_pool = "thread"
    if resolved_pool == "auto":
        resolved_pool = _calibrate_hash_pool(
            bus, config, records, ThreadPoolExecutor, ProcessPoolExecutor, cancel_token
        )
    bus.log(
        f"Hashing {len(records):,} files (workers={config.workers},"
        f" pool={resolved_pool})…"
    )
    bus.log(
        f"EXIF + scoring signals via exiftool — pipelined,"
        f" {config.exif_workers} parallel process(es)…"
    )
    hash_results: list[HashResult] = [None] * len(records)  # type: ignore[list-item]
    done = 0
    hash_tracker = _StageTracker(STAGE_HASH)
    _emit_stage(bus, hash_tracker, 0, len(records), force=True)
    _emit_stage(bus, exif_tracker, 0, 0, force=True)

    # #451 — N consumer threads, each owning its own ExiftoolProcess.
    consumer_threads = [
        threading.Thread(
            target=_exif_consumer,
            name=f"exif-consumer-{i}",
            daemon=True,
        )
        for i in range(config.exif_workers)
    ]
    for t in consumer_threads:
        t.start()

    use_process = resolved_pool == "process"
    if use_process:
        # #610 — per-device process pools.
        from collections import OrderedDict as _OrderedDict
        from scanner.workers import device_key, hash_workers_for_root
        proc_device_records: "_OrderedDict[str, list[tuple[int, object]]]" = (
            _OrderedDict()
        )
        for idx, r in enumerate(records):
            proc_device_records.setdefault(device_key(r.path), []).append((idx, r))
        proc_device_workers = {
            dev: hash_workers_for_root(dev) for dev in proc_device_records
        }
        bus.log(
            f"Hashing {len(records):,} files across"
            f" {len(proc_device_records)} device(s) [process]: "
            + ", ".join(
                f"{dev or 'local'}={proc_device_workers[dev]}×{len(items)}f"
                for dev, items in proc_device_records.items()
            )
        )
        stop_reads = _SharedCancelFlag()  # the token does not reach another process
        process_pools = {
            dev: ProcessPoolExecutor(
                max_workers=proc_device_workers[dev],
                initializer=init_hash_worker,
                initargs=(stop_reads,),
            )
            for dev in proc_device_records
        }
        futures: dict = {}
        try:
            for dev, items in proc_device_records.items():
                pool = process_pools[dev]
                for _idx, _r in items:
                    fut = pool.submit(run_hash_for_record, _idx, _r)
                    # GROUPING 11 — spill in the executor's callback thread so a
                    # stalled main loop never holds completed signatures in RAM.
                    fut.add_done_callback(lambda f: _spill_future(f, grey_store, thumb_store))
                    futures[fut] = _idx
                # #549(a) — assign to KILL_ON_JOB_CLOSE job.
                _assign_process_pool_to_kill_job(pool)
            for future in _done_until_cancelled(futures, cancel_token):
                idx, outcome = future.result()
                result = _route_outcome(records[idx], outcome)
                if result is not None:
                    hash_results[idx] = result
                    if saver is not None:
                        saver.add(result)
                done += 1
                if done % 100 == 0 or done == len(records):
                    bus.log(f"  Hashed {done:,}/{len(records):,}")
                _emit_stage(bus, hash_tracker, done, len(records))
            if cancel_token():
                stop_reads.set()
                for _p in process_pools.values():
                    _p.shutdown(wait=False, cancel_futures=True)
                # #561 — kill exiftool first so a consumer wedged in a
                # batch unblocks immediately.
                _kill_exif_procs()
                # #564 — drain the bounded exif_queue.
                _drain_queue_nowait(exif_queue)
                for _ in consumer_threads:
                    exif_queue.put(None)
                for t in consumer_threads:
                    t.join(timeout=5)
                logger.warning("Scan cancelled by user during hashing pass")
                bus.failed("Scan cancelled.")
                return
        finally:
            stop_reads.set()  # also when the scan dies on an error
            for future in futures:  # see _hash_batch
                future.cancel()
            for _p in process_pools.values():
                _p.shutdown(wait=False)
    else:
        # #566 — THREAD path: READ stage + COMPUTE stage joined by a
        # bounded queue.
        device_records: "OrderedDict[str, list[tuple[int, object]]]" = (
            OrderedDict()
        )
        for idx, r in enumerate(records):
            device_records.setdefault(device_key(r.path), []).append((idx, r))
        device_workers = {
            dev: hash_workers_for_root(dev) for dev in device_records
        }
        # #551 Phase 2 — read-knee ramp setup (default-OFF).
        read_permits: "dict | None" = None
        ramps: dict = {}
        _last_permits: dict = {}
        _knee_emitted: set = set()
        if config.autotune_read_knee:
            read_permits = {}
            for dev in device_records:
                max_c = device_workers[dev]
                cached = config.autotune_knees.get(dev)
                if _valid_read_knee(cached):
                    read_permits[dev] = threading.Semaphore(cached["knee"])
                    continue
                eligible = sum(
                    1
                    for _i, _r in device_records[dev]
                    if _r.file_type not in ("mp4", "mov", "gif", "skip")
                )
                if max_c <= 1 or eligible < _RAMP_MIN_SCAN_FILES:
                    read_permits[dev] = threading.Semaphore(max_c)
                    continue
                read_permits[dev] = threading.Semaphore(1)
                ramps[dev] = ReadKneeRamp(max_c)
                _last_permits[dev] = 1
        bus.log(
            f"Hashing {len(records):,} files across"
            f" {len(device_records)} device(s): "
            + ", ".join(
                f"{dev or 'local'}={device_workers[dev]}×{len(items)}f"
                for dev, items in device_records.items()
            )
        )

        reader_pools = {
            dev: ThreadPoolExecutor(max_workers=device_workers[dev])
            for dev in device_records
        }
        compute_pool = ThreadPoolExecutor(
            max_workers=os.cpu_count() or 4,
            initializer=init_hash_worker,
            initargs=(cancel_token,),
        )
        # #587/#596 — per-device byte-budget gate.
        byte_budgets = per_device_budgets(
            default_budget_bytes(), list(device_records.keys()), cancel_token.is_set
        )
        out_q: _queue.Queue = _queue.Queue()

        def _gated_read(dev, idx, r):
            """#551 Phase 2 — reader worker wrapped with the per-device permit."""
            acquired = False
            while not cancel_token.is_set():
                if read_permits[dev].acquire(timeout=0.05):
                    acquired = True
                    break
            if not acquired:
                return None, dev, None, None
            ramp = ramps.get(dev)
            level_tag = ramp.current_permits() if ramp is not None else None
            try:
                read_result = read_for_record(idx, r)
            finally:
                read_permits[dev].release()
            t_end = time.monotonic()
            _data = read_result[2]
            byte_budgets[dev].acquire(len(_data) if isinstance(_data, bytes) else 0)
            return read_result, dev, level_tag, t_end

        def _budgeted_read(dev, idx, r):
            """#587 — ungated reader with byte-budget backpressure."""
            read_result = read_for_record(idx, r)
            _data = read_result[2]
            byte_budgets[dev].acquire(len(_data) if isinstance(_data, bytes) else 0)
            return read_result, dev

        def _read_drain() -> None:
            """Drive read futures into hash_in_q; put a None sentinel when done."""
            gated = read_permits is not None
            reader_futures: set = set()
            read = _gated_read if gated else _budgeted_read
            try:
                for dev, items in device_records.items():
                    for _idx, _r in items:
                        reader_futures.add(reader_pools[dev].submit(read, dev, _idx, _r))
            except RuntimeError:  # a cancel has closed the pool, as in #594
                if not cancel_token.is_set():
                    raise
            for fut in as_completed(reader_futures):
                if cancel_token.is_set():
                    break
                try:
                    if gated:
                        read_result, _dev, level_tag, t_end = fut.result()
                        reader_futures.discard(fut)
                        if read_result is None:
                            continue
                        ramp = ramps.get(_dev)
                        if ramp is not None:
                            _data = read_result[2]
                            _nbytes = len(_data) if isinstance(_data, bytes) else 0
                            ramp.record(_nbytes, t_end, level_tag=level_tag)
                            _new = ramp.advance_if_level_done()
                            if _new > _last_permits[_dev]:
                                read_permits[_dev].release(_new - _last_permits[_dev])
                                _last_permits[_dev] = _new
                            if (not ramp.is_ramping()) and _dev not in _knee_emitted:
                                _knee_emitted.add(_dev)
                                if len(ramps) == 1 and ramp.knee() is not None:
                                    _summary = ramp.summary()
                                    _summary["device"] = _dev
                                    _summary["sole_ramping"] = True
                                    bus.read_knee_measured(_summary)
                    else:
                        read_result, _dev = fut.result()
                        reader_futures.discard(fut)
                    while not cancel_token.is_set():
                        try:
                            hash_in_q.put((*read_result, _dev), timeout=0.05)
                            break
                        except _queue.Full:
                            pass
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
            hash_in_q.put(None)  # sentinel — always sent, even on cancel

        def _compute_dispatch() -> None:
            """Pull from hash_in_q, submit compute_from_bytes futures."""
            while not cancel_token.is_set():
                try:
                    item = hash_in_q.get(timeout=0.05)
                except _queue.Empty:
                    continue
                if item is None:
                    break
                c_idx, c_record, c_data, c_dev = item
                n = len(c_data) if isinstance(c_data, bytes) else 0

                def _cb(f, _dev=c_dev, _n=n):
                    byte_budgets[_dev].release(_n)
                    result = f.result()
                    # GROUPING 11 — spill BEFORE out_q, so the queue only ever
                    # holds a small reference to the signature.
                    _spill_grey(result[1], grey_store)
                    _spill_thumb(result[1], thumb_store)
                    out_q.put(result)

                try:
                    compute_pool.submit(
                        compute_from_bytes, c_idx, c_record, c_data
                    ).add_done_callback(_cb)
                except RuntimeError:
                    # #594 — shutdown race: cancel branch may have called
                    # compute_pool.shutdown(cancel_futures=True) between this
                    # loop's cancel_token check and the submit.
                    break

        import threading as _threading
        read_drain_thread = _threading.Thread(
            target=_read_drain, name="hash-read-drain", daemon=True
        )
        compute_dispatch_thread = _threading.Thread(
            target=_compute_dispatch,
            name="hash-compute-dispatch",
            daemon=True,
        )
        read_drain_thread.start()
        compute_dispatch_thread.start()

        cancelled = False
        try:
            for _ in range(len(records)):
                while True:
                    if cancel_token():
                        # cancel_token already set; no separate flag needed.
                        _drain_queue_nowait(hash_in_q)
                        for p in reader_pools.values():
                            p.shutdown(wait=False, cancel_futures=True)
                        compute_pool.shutdown(
                            wait=False, cancel_futures=True
                        )
                        _kill_exif_procs()
                        # #564 — drain the bounded exif_queue.
                        _drain_queue_nowait(exif_queue)
                        for _ in consumer_threads:
                            exif_queue.put(None)
                        for t in consumer_threads:
                            t.join(timeout=5)
                        logger.warning(
                            "Scan cancelled by user during hashing pass"
                        )
                        bus.failed("Scan cancelled.")
                        cancelled = True
                        return
                    try:
                        idx, outcome = out_q.get(timeout=_CANCEL_POLL_S)
                        break
                    except _queue.Empty:
                        continue
                result = _route_outcome(records[idx], outcome)
                if result is not None:
                    hash_results[idx] = result
                    if saver is not None:
                        saver.add(result)
                done += 1
                if done % 100 == 0 or done == len(records):
                    bus.log(f"  Hashed {done:,}/{len(records):,}")
                _emit_stage(bus, hash_tracker, done, len(records))
        finally:
            if cancelled:
                _drain_queue_nowait(hash_in_q)
            read_drain_thread.join(timeout=5)
            compute_dispatch_thread.join(timeout=5)
            for p in reader_pools.values():
                p.shutdown(wait=False)
            compute_pool.shutdown(wait=False)

    # Signal each consumer that no more items are coming and wait
    # for them to drain whatever's still queued.
    for _ in consumer_threads:
        exif_queue.put(None)
    # #607 — cancel-aware post-HASH consumer join.
    while any(t.is_alive() for t in consumer_threads):
        if cancel_token():
            _kill_exif_procs()
            break
        for t in consumer_threads:
            if t.is_alive():
                t.join(timeout=0.5)
                break
    for t in consumer_threads:
        t.join(timeout=5.0)
    if cancel_token():
        logger.warning(
            "Scan cancelled by user during EXIF post-HASH drain"
        )
        bus.failed("Scan cancelled.")
        return

    if saver is not None:
        saver.save()  # grouping throws the small pictures away
    if known:
        read = iter(hash_results)
        hash_results = [known[at] if at in known else next(read) for at in range(len(found_records))]
    found = [r for r in hash_results if r is not None]
    hash_results = without_repeats(found)
    if len(found) > len(hash_results):
        bus.log(
            f"  {len(found) - len(hash_results):,} files were found twice, because two"
            " folders lead to the same place. Each counts once."
        )
    _report_grey_failures(bus, grey_store.failures, "could not be stored")

    if skipped:
        bus.log(f"  Skipped {len(skipped):,} unreadable file(s):")
        for p, exc_type, exc_msg in skipped[:10]:
            bus.log(f"    {p}  [{exc_type}: {exc_msg}]")
        if len(skipped) > 10:
            bus.log(f"    … and {len(skipped) - 10:,} more")

    # --- 3 (continued). EXIF post-processing ---
    et_records = [r for r in hash_results if r.record.file_type != "skip"]
    if exiftool_missing[0]:
        bus.log(
            "WARNING: exiftool not found on PATH — EXIF dates for HEIC/RAW/video"
            " and scoring signals (GPS, EXIF census, XMP provenance) and Live Photo"
            " pairing (ContentIdentifier) unavailable"
            " for those formats. JPEG scoring signals and the JPEG"
            " ContentIdentifier are read in memory and are kept (#786).\n"
            "Install from https://exiftool.org/ and add to PATH."
        )
    elif et_records:
        _emit_stage(bus, exif_tracker, exif_done[0], exif_total[0], force=True)
        found_dates = sum(1 for e in extracts.values() if e.exif_date is not None)
        with_gps = sum(1 for e in extracts.values() if e.gps_present)
        wedge_note = f", {exif_wedges[0]:,} wedged" if exif_wedges[0] else ""
        bus.log(
            f"  EXIF done — {len(extracts):,} files,"
            f" {found_dates:,} dates, {with_gps:,} with GPS{wedge_note}"
        )

    # Backfill exif_date from the extracts dict for any record still missing
    # one. Runs REGARDLESS of exiftool availability: #786 populates `extracts`
    # for JPEG from the in-memory PIL pass independently of exiftool, so a JPEG
    # whose date lives only in XMP must not be left UNDATED in exiftool-missing
    # mode while apply_scoring_to_rows scores it WITH that date — an internally
    # inconsistent row (#793). For formats that DO need exiftool (HEIC/RAW/video)
    # there is no extract in exiftool-missing mode, so those are untouched.
    for r in et_records:
        extract = extracts.get(r.record.path)
        if extract is not None and r.exif_date is None:
            r.exif_date = extract.exif_date
    _backfill_content_identifier(et_records, extracts)
    _backfill_camera(et_records, extracts)

    same_videos = compare_videos(hash_results, cancel_token, bus, look_cache)
    if cancel_token():
        logger.warning("Scan cancelled by user while comparing videos")
        bus.failed("Scan cancelled.")
        return
    if keep_facts is not None:
        keep_facts(hash_results, extracts, same_videos)
    decide_and_write(
        config, cancel_token, bus, hash_results, extracts, grey_store, thumb_store,
        keep_thumbnail, shot_answers=shot_answers, skipped=len(skipped),
        known_files=saver.memory if saver is not None else None, unread=unread,
        same_videos=same_videos.pairs if same_videos else (),
    )


def compare_videos(
    hash_results: list[HashResult],
    cancel_token: _CancelToken,
    bus: ScanProgressBus,
    look_cache: LookCache | None = None,
) -> SameVideos | None:
    """The videos that show one recording; ``None`` without ffmpeg. Needs the content
    identifiers."""
    from infrastructure.video_reader import VideoReader

    videos = videos_to_compare(hash_results)
    if not videos:
        return SameVideos([], 0)
    reader = VideoReader.find(cancel_token)
    if reader is None:
        bus.log(
            "WARNING: ffmpeg and ffprobe not found next to the app or on PATH — videos are"
            " grouped only when their files are equal."
        )
        return None
    bus.log(f"Comparing {len(videos):,} videos…")
    tracker = _StageTracker(STAGE_VIDEO)
    _emit_stage(bus, tracker, 0, len(videos), force=True)
    same = find_same_videos(
        videos, reader, look_cache, cancel_token,
        lambda done, total: _emit_stage(bus, tracker, done, total),
    )
    bus.log(f"  {len(same.pairs):,} pair(s) show the same recording.")
    if same.unread and not cancel_token():
        bus.log(
            f"  {same.unread:,} video(s) are not compared: ffmpeg did not find all ten pictures"
            " (very short, damaged, few pictures a second, or a file that did not answer)."
        )
    return same


def decide_and_write(
    config: ScanConfig,
    cancel_token: _CancelToken,
    bus: ScanProgressBus,
    hash_results: list[HashResult],
    extracts: dict[Path, MediaExtract],
    grey_store: GreySigStore,
    thumb_store: ThumbStore,
    keep_thumbnail: KeepThumbnail | None = None,
    *,
    shot_answers: Memory | None = None,
    skipped: int = 0,
    read_photos: bool = True,
    known_files: KnownFiles | None = None,
    unread: Collection[str] = (),
    same_videos: Iterable[tuple[str, str]] = (),
) -> None:
    """Group the files, mark them and write the list.

    The second half of a scan. It works on what the first half learned, so
    ``scripts/scan_replay.py`` runs the same code on stored facts. With
    ``read_photos`` off, no photo is opened again: the small copies keep their first
    reason, and no two photos are found to be two shots. Nothing else depends on these
    steps."""
    from core.app_service.similarity_pass import apply_similarity_to_rows
    from core.app_service.same_pixels_pass import name_same_pixels
    from core.app_service.small_copy_pass import name_reduced_copies
    from scanner.dedup import classify
    from scanner.manifest import write_manifest
    from scanner.scoring import apply_scoring_to_rows
    from scanner.similarity import SIMILARITY_RECIPE
    from scanner.small_copy import SMALL_COPY_RECIPE
    from infrastructure.read_files import SMALL_COPIES

    grey_put_failures = grey_store.failures

    # --- 4. Classify ---
    if cancel_token():
        logger.warning("Scan cancelled by user before classify pass")
        bus.failed("Scan cancelled.")
        return
    from core.services.auto_select import prefer_what_people_wrote
    from core.services.auto_select_rules import describe_rules
    from core.services.burst_grouping import start_way

    bus.log(describe_rules(config.auto_select_rules))
    grouping = start_way(config.burst_grouping)
    bus.log(f"The new list opens grouped by {grouping.replace('_', ' ')}.")
    bus.log("Classifying…")
    classify_tracker = _StageTracker(STAGE_CLASSIFY)
    _emit_stage(bus, classify_tracker, 0, 0, force=True)
    rows = classify(
        hash_results,
        threshold=config.threshold,
        mean_color_threshold=config.mean_color_threshold,
        dhash_threshold=config.dhash_threshold,
        source_priority=config.source_priority,
        # PR-4a — B5 (burst) and B7 (screenshot) act at classify, in every mode.
        burst_stacks=config.auto_select_rules.b5,
        screenshot_demotion=config.auto_select_rules.b7,
        cancelled=cancel_token,
        progress=lambda done, total: _emit_stage(bus, classify_tracker, done, total),
        same_videos=same_videos,
    )
    _emit_stage(bus, classify_tracker, 1, 1, force=True)
    _report_grey_failures(
        bus, grey_store.failures - grey_put_failures, "could not be read"
    )
    # GROUPING 11 — classify is the last reader; free the disk before scoring.
    grey_store.close_and_delete()

    # --- 4.5: score within each duplicate group (#187) ---
    if cancel_token():
        logger.warning("Scan cancelled by user before scoring pass")
        bus.failed("Scan cancelled.")
        return
    score_tracker = _StageTracker(STAGE_SCORE)
    _emit_stage(bus, score_tracker, 0, 0, force=True)
    apply_scoring_to_rows(rows, extracts)
    preferred = prefer_what_people_wrote(rows)
    if preferred:
        bus.log(
            f"{preferred:,} file(s) rank first among equal pictures, because they hold a"
            " rating, a keyword, another text or the clip of a Live Photo that the others lack."
        )
    _emit_stage(bus, score_tracker, 1, 1, force=True)

    # --- 4.6: optional auto-select keepers (#212, #393) ---
    if cancel_token():
        logger.warning("Scan cancelled by user before auto-select pass")
        bus.failed("Scan cancelled.")
        return
    keepers: set[str] = set()
    non_keepers: "set[str] | None" = None
    if config.auto_select_enabled:
        from collections import Counter

        from core.services.auto_select import (
            groups_needing_look,
            plan_auto_select,
            rule_trace,
        )
        confirm_below = config.auto_select_confirm_below
        answers = None
        if known_files is not None:
            answers = {} if config.read_every_file else known_files.numbers(SMALL_COPY_RECIPE, SMALL_COPIES)
        looked_at, confirmed = name_reduced_copies(
            rows,
            cancel_token,
            lambda count: bus.log(f"Comparing {count:,} smaller copies without a date in full detail…"),
            answers,
        ) if read_photos else (0, 0)
        if answers and read_photos:
            known_files.keep_numbers(answers, SMALL_COPY_RECIPE, SMALL_COPIES)
        if looked_at:
            bus.log(f"  {confirmed:,} of {looked_at:,} look like a smaller copy; they stay for you to decide.")
        if cancel_token():
            logger.warning("Scan cancelled by user during auto-select pass")
            bus.failed("Scan cancelled.")
            return
        doubted = _doubt(rows, config)
        if doubted:
            bus.log(_UNPROVEN.format(len(doubted)))
        looked_at, again, sure = name_same_pixels(
            rows,
            confirm_below=confirm_below,
            cancelled=cancel_token,
            starting=lambda count: bus.log(f"Comparing {count:,} photos with the kept file pixel by pixel…"),
        ) if read_photos else (0, set(), set())
        if looked_at:
            bus.log(f"  {len(again):,} of {looked_at:,} show the very same picture; they stay for you to decide.")
        if cancel_token():
            logger.warning("Scan cancelled by user during auto-select pass")
            bus.failed("Scan cancelled.")
            return
        # Such a copy does not hold back the stamp of the better file, like a doubted one.
        doubted = (doubted | again) - sure
        look_groups = groups_needing_look(rows, confirm_below)
        stamped, deletes = plan_auto_select(
            rows,
            aggressive=config.auto_select_aggressive_delete,
            confirm_below=confirm_below,
            rules=config.auto_select_rules,
            doubted=doubted,
        )
        # Traced before the KEEP stamp below rewrites row actions.
        trace = Counter(rule_trace(
            rows,
            stamped,
            aggressive=config.auto_select_aggressive_delete,
            confirm_below=confirm_below,
            rules=config.auto_select_rules,
        ).values())
        for row in rows:
            if row.source_path in stamped:
                row.action = "KEEP"
        bus.log(
            f"Auto-select: marked {len(stamped):,} keeper(s);"
            f" {len(look_groups):,} group(s) got none, because a file is not surely a copy"
            f" (confirm below {confirm_below})."
        )
        if config.auto_select_aggressive_delete:
            bus.log(
                f"Auto-select aggressive: marked {len(deletes):,} row(s) for delete."
            )
            bus.log(
                f"Auto-select rules: B3 marked {trace['B3:delete']:,} delete;"
                f" B6 marked {trace['B6:delete']:,} delete;"
                f" spared B3 {trace['B3:spared']:,}, B4 {trace['B4:spared']:,},"
                f" B8 {trace['B8:spared']:,}."
            )
        keepers = stamped
        non_keepers = deletes or None
    else:
        doubted = _doubt(rows, config)
        if doubted:
            bus.log(_UNPROVEN.format(len(doubted)))

    from core.services.auto_select import call_other_shots_similar, copies_of_kept

    copies = (
        copies_of_kept(rows, non_keepers or ())
        if config.auto_select_enabled and config.auto_select_aggressive_delete
        else None
    )
    other_shots = call_other_shots_similar(rows, non_keepers or ())
    if other_shots:
        bus.log(
            f"{other_shots:,} file(s) look the same as another one but were taken at"
            " another moment: similar, not exact."
        )

    # --- 4.7: how alike each grouped picture and its group's Ref look ---
    # After auto-select: a KEEP stamp is Ref tier, so it can move the Ref the
    # review screen shows, and the number is measured against that Ref.
    if cancel_token():
        logger.warning("Scan cancelled by user before similarity pass")
        bus.failed("Scan cancelled.")
        return
    bus.log("Measuring similarity against each group's Ref…")
    similarity_tracker = _StageTracker(STAGE_SIMILARITY)
    numbers = {}
    if known_files is not None and not config.read_every_file:
        numbers = known_files.numbers(SIMILARITY_RECIPE)
    earlier = set(numbers)
    measured = apply_similarity_to_rows(
        rows, hash_results, cancel_token,
        lambda done, total: _emit_stage(bus, similarity_tracker, done, total),
        numbers,
    )
    if known_files is not None:
        known_files.keep_numbers(numbers, SIMILARITY_RECIPE)
    bus.log(f"Similarity: measured {measured:,} picture(s) against their group's Ref.")
    if earlier:
        bus.log(f"  {len(earlier & set(numbers)):,} of {len(numbers):,} pairs were known from an earlier scan.")
    if thumb_store.failures:
        bus.log(
            f"  WARNING: {thumb_store.failures:,} thumbnail(s) could not be stored or"
            " read; those files show no similarity number"
        )
    if keep_thumbnail is not None:
        stored, failed = hand_over_thumbnails(rows, hash_results, keep_thumbnail, cancel_token)
        bus.log(f"Thumbnails: saved {stored:,} new one(s) for the review screen.")
        if failed:
            bus.log(
                f"  WARNING: {failed:,} thumbnail(s) could not be saved; the review"
                " screen makes those itself"
            )
    # That was the last reader; free the disk before the write.
    thumb_store.close_and_delete()

    for line in _summary(rows, skipped, config.locale):
        bus.log(line)

    def write_list(path: Path, two_shots: Collection[tuple[str, str]] = ()) -> None:
        write_manifest(
            rows,
            path,
            keepers=keepers if (keepers or non_keepers) else None,
            non_keepers_for_delete=non_keepers,
            grouping=grouping,
            two_shots=two_shots,
            copies=copies,
            folders=[str(folder) for folder in config.sources.values()],
            unread=unread,
        )

    # --- 4.8: which photos the review need not ask about, as something moved in them ---
    two_shots = (
        _find_two_shots(write_list, shot_answers, cancel_token, bus) if read_photos else ()
    )

    # --- 5. Write manifest (atomic incl. auto-select decisions — #651) ---
    if cancel_token():
        logger.warning("Scan cancelled by user before manifest write")
        bus.failed("Scan cancelled.")
        return
    bus.log(f"Writing manifest → {config.output_path}")
    write_tracker = _StageTracker(STAGE_WRITE)
    _emit_stage(bus, write_tracker, 0, 0, force=True)
    write_list(config.output_path, two_shots)
    _emit_stage(bus, write_tracker, 1, 1, force=True)
    if keepers or non_keepers:
        bus.log("Auto-select: decisions written (no keeper is locked).")

    bus.log("Done.")
    bus.finished(str(config.output_path))


def _summary(rows: list, skipped: int, locale: str) -> list[str]:
    """The lines of the summary, in English when ``locale`` does not work. Trouble with a
    text must not cost the scan, whose list is not written yet."""
    import io
    from contextlib import redirect_stdout

    from scanner.manifest import print_summary

    for language in (locale, "en"):
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                print_summary(rows, skipped=skipped, locale=language)
            return buf.getvalue().splitlines()
        except Exception as error:  # noqa: BLE001
            logger.exception("No summary in {!r}: {}", language[:20], error)
    return []


def _doubt(rows: list, config: ScanConfig) -> set[str]:
    """After every scan, as "Keep best" trusts what the scan calls a copy. The rules say
    what the scan may mark, so they count only when it marks."""
    from core.services.auto_select import DEFAULT_CONFIRM_BELOW, doubt_unproven_copies
    from core.services.auto_select_rules import DEFAULT_RULES

    if config.auto_select_enabled and config.auto_select_aggressive_delete:
        return doubt_unproven_copies(
            rows, confirm_below=config.auto_select_confirm_below, rules=config.auto_select_rules
        )
    return doubt_unproven_copies(rows, confirm_below=DEFAULT_CONFIRM_BELOW, rules=DEFAULT_RULES)


def _find_two_shots(
    write_list: Callable[[Path], None], answers: Memory | None, cancel_token: _CancelToken, bus: ScanProgressBus
) -> set[tuple[str, str]]:
    """Compare the photos that the review would ask about. It reads them from a list of
    its own: the user's list stays as it is until the scan is done."""
    import tempfile

    if cancel_token():
        return set()
    tracker = _StageTracker(STAGE_TWO_SHOTS)
    _emit_stage(bus, tracker, 0, 0, force=True)
    try:
        with tempfile.TemporaryDirectory(prefix="photo-manager-list-", ignore_cleanup_errors=True) as folder:
            draft = Path(folder) / "list.sqlite"
            write_list(draft)
            questions = open_questions(draft)
        found = find_two_shots(
            questions, answers, cancel_token,
            lambda done, total: _emit_stage(bus, tracker, done, total),
        )
    except Exception as error:  # noqa: BLE001  (hours of scanning must not be lost for this)
        logger.exception("Two shots: not compared: {}", error)
        bus.log("Two shots: the similar photos could not be compared; the review asks about them.")
        return set()
    if found.groups:
        bus.log(
            f"Two shots: something moved between the photos of {found.settled:,} of"
            f" {found.groups:,} group(s) with similar photos; these ask nothing."
        )
    if found.left:
        bus.log(f"  {found.left:,} group(s) were not compared for want of time; the next scan does it.")
    return found.two_shots
