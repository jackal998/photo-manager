"""Batch EXIF date extraction via exiftool's -stay_open mode."""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from scanner.media import is_video

if TYPE_CHECKING:
    from PIL import Image


# #465 — base read budget for ``ExiftoolProcess.execute()``, per file. Each
# file is sent as its OWN ``-execute`` (see ``_execute_in_batches``). Perl
# block-buffers stdout when it writes to a pipe and flushes at the ``{ready}``
# sentinel, so with one path per call the flush lands once per file and the
# idle timer in ``execute()`` measures one file's silence, not a batch's.
# The base covers a bandwidth-starved NAS during the HASH stage: 8 hash
# workers saturating the link (~12 MB/s) left whole 16-file calls silent for
# more than 360 s while exiftool was still alive. A wedged exiftool (corrupt
# input, dropped SMB session, kernel pipe stall) still exceeds the budget and
# raises ``ExiftoolTimeout``; the caller closes it and rotates to a fresh
# process.
_EXIFTOOL_READ_TIMEOUT_SECONDS = 300.0
# Cost units of one path (see ``_path_units``): an image is 1 unit, a video is
# ``_EXIFTOOL_VIDEO_UNITS``. The per-unit term of the budget covers
# file-size-dependent seeks, which is what makes a long video need more time.
_EXIFTOOL_VIDEO_UNITS = 4
# Measured under scan load on the owner's NAS (2026-11-05): a HEIC costs
# ~8.6 s per file (40 files: first 8 KB of output after 86 s); 12 s is ~1.4x
# that. A multi-GB MOV (4 units) gets 48 s.
_EXIFTOOL_UNIT_SECONDS = 12.0


def _path_units(path) -> int:
    """Cost units of one path: a video is ``_EXIFTOOL_VIDEO_UNITS``, else 1."""
    return _EXIFTOOL_VIDEO_UNITS if is_video(str(path)) else 1


def execute_budget(paths) -> float:
    """Read budget (seconds) for one ``-execute`` call over ``paths``:
    ``_EXIFTOOL_READ_TIMEOUT_SECONDS`` plus ``_EXIFTOOL_UNIT_SECONDS`` per
    cost unit. Callers pass a single path (one path per ``-execute``)."""
    units = sum(_path_units(p) for p in paths)
    return _EXIFTOOL_READ_TIMEOUT_SECONDS + units * _EXIFTOOL_UNIT_SECONDS


def _timeout_error(args: list, read_timeout: float, started: float) -> "ExiftoolTimeout":
    """Build the ``ExiftoolTimeout`` for an idle ``-execute``, carrying the
    path count and elapsed time so a log line alone can diagnose it. Option
    arguments start with ``-``; every other argument is a path. With one path
    (one path per ``-execute``) the message names the file that wedged."""
    paths = [str(a) for a in args if not str(a).startswith("-")]
    elapsed = time.monotonic() - started
    where = f" reading {paths[0]}" if len(paths) == 1 else ""
    return ExiftoolTimeout(
        f"exiftool stdout idle for {read_timeout}s{where} ({len(paths)} paths, "
        f"{elapsed:.1f}s since -execute) — process appears wedged "
        "(corrupt input, dropped NAS, kernel pipe stall, or stay_open "
        "deadlock). Caller should close + rotate to a fresh ExiftoolProcess."
    )


class ExiftoolTimeout(Exception):
    """Raised by :meth:`ExiftoolProcess.execute` when the stdout reader
    thread doesn't produce a line within the timeout window. Signals a
    wedged exiftool — caller should ``close()`` the process (force-kill
    path) and rotate to a fresh instance.
    """


class ExiftoolBatchTimeout(ExiftoolTimeout):
    """An :class:`ExiftoolTimeout` from :func:`_execute_in_batches` that says
    how far the batch got, so the caller can resume after the wedged file.

    ``completed`` holds the parsed records of ``completed_paths`` (the files
    read before the wedge); ``failed_path`` is the file that wedged;
    ``remaining`` holds the files after it, none of which were sent.
    """

    def __init__(
        self,
        message: str,
        *,
        completed: list,
        completed_paths: list,
        failed_path,
        remaining: list,
    ) -> None:
        super().__init__(message)
        self.completed = completed
        self.completed_paths = completed_paths
        self.failed_path = failed_path
        self.remaining = remaining

# Suppress the fresh-console window Windows allocates for a console-subsystem
# child (exiftool) spawned by a windowed-subsystem parent (PyInstaller
# ``--noconsole`` build, PR #420). On POSIX the constant is undefined, so we
# fall back to 0 — a no-op ``creationflags`` value on every platform.
_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


# #460 — Windows Job Object: when the parent process dies for ANY reason
# (graceful exit, crash, Task Manager force-kill, Explorer-freeze followed
# by user force-quit), the kernel closes the last handle to the job and
# terminates every process assigned to it. Without this, an ungraceful
# parent exit orphans the ``exiftool`` children — and on Windows, orphan
# exiftool processes holding file handles into a scanned tree are what
# triggers the user-reported Explorer freeze (the root cause of #460).
#
# Lazy + import-safe: the job handle is created once per Python process on
# first use. On POSIX or when pywin32 is unavailable (development checkout
# without optional deps installed), ``_get_kill_on_close_job()`` returns
# ``None`` and child-assignment becomes a no-op — preserving the pre-#460
# Popen behaviour exactly.
_KILL_ON_CLOSE_JOB = None  # type: ignore[var-annotated]


def _get_kill_on_close_job():
    """Return a process-wide Job Object with ``KILL_ON_JOB_CLOSE`` set, or
    ``None`` on non-Windows / when pywin32 is unavailable. The handle is
    intentionally leaked for the lifetime of the Python process — closing
    it would kill all assigned children prematurely.
    """
    global _KILL_ON_CLOSE_JOB
    if _KILL_ON_CLOSE_JOB is not None:
        return _KILL_ON_CLOSE_JOB
    if sys.platform != "win32":
        return None
    try:
        import win32job  # type: ignore[import-not-found]
    except ImportError:
        # pywin32 not installed in this checkout — fall back to the
        # legacy orphan-on-parent-death behaviour rather than refusing
        # to scan.
        return None
    try:
        job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(
            job, win32job.JobObjectExtendedLimitInformation
        )
        info["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(
            job, win32job.JobObjectExtendedLimitInformation, info
        )
    except Exception:  # pylint: disable=broad-exception-caught
        # Any Win32 failure (rare — sandboxed CI, denied
        # SeAssignPrimaryToken, etc.) degrades to legacy behaviour
        # rather than failing the scan.
        return None
    _KILL_ON_CLOSE_JOB = job
    return job


def assign_pid_to_kill_job(pid: int) -> bool:
    """Assign process ``pid`` to the process-wide ``KILL_ON_JOB_CLOSE`` job so
    an ungraceful parent exit (crash / Task Manager force-kill) terminates it
    too. Returns ``True`` if assigned, ``False`` on no-op — POSIX, pywin32
    missing, no job, or any Win32 failure.

    #460 originally covered only the exiftool children (assigned inline in
    ``ExiftoolProcess.__init__``). #549(a) extracts that to this shared helper
    so the ``ProcessPoolExecutor`` hash workers — which read the source disks
    directly and otherwise orphan on a hard parent-kill — get the same guard.

    The parent process holds the sole job handle (intentionally leaked in
    ``_get_kill_on_close_job``), so assigning a child here keeps the
    last-handle-closes-on-parent-death semantics intact. Fail-open by design:
    a miss just means that one process orphans on a hard kill (pre-#460
    behaviour), never a scan abort.
    """
    job = _get_kill_on_close_job()
    if job is None:
        return False
    try:
        import win32api  # type: ignore[import-not-found]
        import win32job  # type: ignore[import-not-found]
        # PROCESS_ALL_ACCESS = 0x001F0FFF (documented Win32 constant) — needed
        # for AssignProcessToJobObject to transfer the process into the job.
        #
        # IMPORTANT: keep the PyHANDLE as a live local — do NOT wrap in int().
        # int(pyhandle) drops the PyHANDLE object, which closes the OS handle
        # immediately on GC, leaving AssignProcessToJobObject a stale handle
        # → ERROR_INVALID_HANDLE (6). This was the silent regression in #555:
        # assign always returned False, nothing was ever in the kill-on-close
        # job, and exiftool + process-pool workers orphaned on hard parent-kill.
        handle = win32api.OpenProcess(0x001F0FFF, False, pid)
        win32job.AssignProcessToJobObject(job, handle)
        return True
    except Exception:  # pylint: disable=broad-exception-caught
        # Already-in-another-job (pre-Win8 no-nesting), denied access, etc. —
        # leave the process unjailed rather than abort the scan.
        return False


def _process_in_any_job() -> bool:
    """Return ``True`` if this process already belongs to *any* Windows Job
    Object, ``False`` if it is job-free, and ``True`` (fail-safe) on POSIX /
    missing pywin32 / any Win32 error.

    #558 — gating exiftool's kill-on-close assignment on this is what makes
    re-enabling #460's hard-exit reaping SAFE. ``exiftool.exe`` is a PAR
    self-extracting Perl executable: it re-execs a child interpreter (a
    *grandchild* of this process) that does the actual tag extraction. When
    our ``KILL_ON_JOB_CLOSE`` job is assigned while we are ALREADY inside
    another job (the GitHub Actions runner, some console hosts, RDP /
    Task-Scheduler launches), our job nests under that outer job; the
    grandchild interpreter is then force-joined to the whole chain and the
    outer job's limits intersect onto it, corrupting the extended EXIF pass
    non-deterministically (#556: ``s42_scoring`` NULL ``exif_tag_count``).
    The process-pool hash workers never hit this — they are single leaf
    processes with no grandchild.

    Rather than fight the nesting (``CREATE_BREAKAWAY_FROM_JOB`` depends on the
    outer job permitting breakaway, which is undocumented and — empirically,
    on Win10 under a session host — unreliable), we simply DON'T jail when
    already nested. Nothing is lost by skipping: when the parent is in a job,
    that outer owner (e.g. the CI runner) already reaps the whole tree on its
    own teardown. Reaping is only *needed* on a bare desktop — exactly the
    case where we are NOT in a job.

    Fail-safe direction: any uncertainty returns ``True`` ("treat as already
    owned by someone else → don't add our own job"), which is the
    no-corruption choice.
    """
    if sys.platform != "win32":
        return True
    try:
        import win32api  # type: ignore[import-not-found]
        import win32job  # type: ignore[import-not-found]

        # Pass ``None`` as the job handle to ask "in ANY job?" rather than a
        # specific one (documented pywin32 / Win32 ``IsProcessInJob`` contract).
        return bool(win32job.IsProcessInJob(win32api.GetCurrentProcess(), None))
    except Exception:  # pylint: disable=broad-exception-caught
        return True


class ExiftoolProcess:
    """Persistent exiftool process for batch EXIF reads.

    Uses ``-stay_open True`` for performance — avoids subprocess overhead
    per file. Pattern originally from ``sync_takeout.py``; revised after
    photo-manager#145 to:

    * Separate stdout and stderr on **distinct OS pipes** (not merged via
      ``subprocess.STDOUT``). For any output large enough to fill the OS
      pipe buffer (~64 KB on Linux/Windows — i.e. several hundred files
      in one ``-stay_open`` batch) the kernel flushes stdout in chunks,
      and exiftool's progress messages on stderr can splice INTO stdout
      at the byte level. Concretely we have observed:
      ``"EXIF:DateTimeOriginal": "2 3360 image files read\\n024:..."``
      — the progress line spliced between bytes ``2`` and ``024:...`` of
      a date string. With the old line-positional parser this corrupted
      one date silently. Under JSON, it makes ``json.loads`` fail on the
      whole batch, returning empty results for every file. The fix on
      both ends: (a) read stderr on a daemon thread so exiftool never
      blocks on a full stderr pipe, and (b) keep the streams structurally
      separate so byte-level interleaving is impossible.
    * ``execute()`` appends any captured stderr to the returned string
      (after stdout, on a new line) so callers that grep for
      ``"error"`` / ``"warning"`` still see those words. JSON callers
      slice on ``[ ... ]`` so the trailing stderr text is harmless to
      them either way.
    """

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            ["exiftool", "-stay_open", "True", "-@", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
        )
        # #558 — re-enable #460's hard-exit reaping for exiftool, but ONLY
        # when this process is not already inside another Job Object. Jailing a
        # live ``-stay_open`` exiftool while nested under an outer job (CI
        # runner / console host) corrupts its extended pass — see
        # ``_process_in_any_job`` for the PAR-grandchild mechanism (#556:
        # ``s42_scoring`` NULL ``exif_tag_count`` for a non-deterministic
        # subset of files). On a bare desktop (not in a job) we still want the
        # kill-on-close guard so an ungraceful parent exit (crash / Task
        # Manager force-kill) doesn't orphan exiftool and leave file handles
        # into the scanned tree — the Explorer-freeze #460 was filed for.
        # #561 already hard-kills exiftool on the *graceful* cancel/close path;
        # this gate covers the *hard*-exit path without the #556 corruption.
        if not _process_in_any_job():
            assign_pid_to_kill_job(self.proc.pid)
        self._stderr_buf: list[str] = []
        self._stderr_lock = threading.Lock()
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr, daemon=True
        )
        self._stderr_thread.start()
        # #465 — stdout reader thread mirrors the stderr drain pattern.
        # ``queue.Queue`` is thread-safe; the ``execute()`` consumer uses
        # ``get(timeout=...)`` to detect wedges instead of blocking on
        # ``readline()`` indefinitely. A ``None`` enqueued by the reader
        # signals EOF / read error so ``execute()`` can exit cleanly.
        self._stdout_queue: queue.Queue[Optional[str]] = queue.Queue()
        self._stdout_thread = threading.Thread(
            target=self._drain_stdout, daemon=True
        )
        self._stdout_thread.start()

    def _drain_stderr(self) -> None:
        """Continuously pull lines off the stderr pipe so exiftool never
        blocks on a full pipe buffer. Lines are buffered in
        ``_stderr_buf`` for ``execute()`` to harvest.
        """
        while True:
            try:
                line = self.proc.stderr.readline()
            except Exception:  # pylint: disable=broad-exception-caught
                # The proc may have closed; exit the drain thread silently.
                break
            if not line:
                break
            with self._stderr_lock:
                self._stderr_buf.append(line)

    def _drain_stdout(self) -> None:
        """Continuously pull lines off the stdout pipe and queue them for
        :meth:`execute`. A ``None`` sentinel is enqueued on EOF / read
        error so ``execute()`` can detect process death without polling.
        """
        while True:
            try:
                line = self.proc.stdout.readline()
            except Exception:  # pylint: disable=broad-exception-caught
                # The proc may have closed; signal EOF and exit.
                self._stdout_queue.put(None)
                break
            if not line:
                self._stdout_queue.put(None)
                break
            self._stdout_queue.put(line)

    def execute(
        self, args: list, read_timeout: float = _EXIFTOOL_READ_TIMEOUT_SECONDS,
    ) -> str:
        """Send args to exiftool, return stdout (with any stderr appended)
        up to the ``{ready}`` sentinel.

        Raises :class:`ExiftoolTimeout` if the stdout reader thread
        doesn't yield a line within ``read_timeout`` seconds. Perl
        block-buffers stdout on a pipe, so that wait can span the whole
        ``-execute``; callers send one path per call and size
        ``read_timeout`` with :func:`execute_budget`, which makes it a
        per-file budget. Exceeding it
        indicates a wedged exiftool process — the caller should ``close()``
        it (force-kill path) and rotate to a fresh instance.
        """
        cmd = "\n".join(str(a) for a in args) + "\n-execute\n"
        started = time.monotonic()
        self.proc.stdin.write(cmd)
        self.proc.stdin.flush()
        lines = []
        while True:
            try:
                line = self._stdout_queue.get(timeout=read_timeout)
            except queue.Empty:
                raise _timeout_error(args, read_timeout, started)
            if line is None:
                # EOF / read error — process is dead. Break and return
                # whatever stdout we accumulated; stderr appended below.
                break
            stripped = line.rstrip("\n")
            if stripped == "{ready}":
                break
            lines.append(stripped)
        stdout_text = "\n".join(lines)
        with self._stderr_lock:
            err_text = "".join(self._stderr_buf)
            self._stderr_buf.clear()
        if err_text:
            # Append on a new line so JSON parsers slicing on ``[ ... ]``
            # remain unaffected, while text-grep callers still see
            # "error" / "warning" in the result.
            return stdout_text + "\n" + err_text.rstrip("\n")
        return stdout_text

    def close(self) -> None:
        try:
            self.proc.stdin.write("-stay_open\nFalse\n")
            self.proc.stdin.flush()
            self.proc.wait(timeout=10)
        except Exception:  # pylint: disable=broad-exception-caught
            self.proc.kill()

    def kill(self) -> None:
        """Hard-kill the exiftool subprocess immediately, from any thread.

        Unlike :meth:`close` (graceful ``-stay_open False``), this terminates
        the process NOW. #561 — used by the scan cancel path: a consumer thread
        wedged inside a 500-file ``batch_read_extracts`` only checks the cancel
        flag between ``exif_queue.get`` calls, so it would otherwise hang the
        cancel ``join`` until the whole batch finished (and then orphan the
        process, since exiftool is un-jailed per #556). Killing the subprocess
        drops EOF onto the consumer's stdout queue, so its ``execute()`` returns
        promptly (the ``line is None`` break, not the per-file read budget) and the
        consumer exits on its next cancel check. ``subprocess.Popen.kill`` is
        safe to call from a thread other than the one using the process;
        best-effort / idempotent.
        """
        try:
            self.proc.kill()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    def __enter__(self) -> "ExiftoolProcess":
        return self

    def __exit__(self, *_) -> None:
        self.close()


_EXIF_DATE_FMT = "%Y:%m:%d %H:%M:%S"
_VALID_SENTINEL = "-"
_ZERO_DATE = "0000:00:00 00:00:00"


def _parse_exiftool_json(output: str) -> list[dict]:
    """Extract the JSON array from a ``-j -G`` exiftool invocation.

    ``ExiftoolProcess.execute()`` appends any captured stderr after stdout,
    so the raw output may contain status messages (e.g. ``    3 image files
    read``) before or after the JSON blob. Slice by the outermost
    ``[ ... ]`` so leading/trailing non-JSON text doesn't break parsing,
    and fall back to an empty list on any malformation.

    Why JSON over the previous ``-s3 -f`` line-positional shape
    (photo-manager#145): each record carries its own ``SourceFile`` field,
    so records bind to paths by **identity** instead of position.
    Reordered records, missing records, extra records, inserted status
    messages — none can misalign the parser anymore. The drift bug class
    is structurally eliminated, not patched.
    """
    start = output.find("[")
    end = output.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(output[start:end + 1])
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _execute_in_batches(
    et: ExiftoolProcess, fixed_args: list, paths: list,
) -> list[dict]:
    """Run each path through exiftool as its own ``-execute`` call, with that
    file's read budget (:func:`execute_budget`). One path per call makes the
    ``{ready}`` flush per file, so the idle timer is a per-file timer.
    Returns the concatenated JSON records. On a wedge it raises
    :class:`ExiftoolBatchTimeout` carrying the records read so far."""
    records: list[dict] = []
    for i, path in enumerate(paths):
        try:
            output = et.execute(
                fixed_args + [str(path)],
                read_timeout=execute_budget([path]),
            )
        except ExiftoolTimeout as exc:
            raise ExiftoolBatchTimeout(
                str(exc),
                completed=records,
                completed_paths=list(paths[:i]),
                failed_path=path,
                remaining=list(paths[i + 1:]),
            ) from exc
        records.extend(_parse_exiftool_json(output))
    return records


def parse_exif_date(raw: str) -> Optional[datetime]:
    raw = raw.strip()
    if not raw or raw == _VALID_SENTINEL or raw.startswith(_ZERO_DATE[:4] + ":"):
        return None
    # Strip timezone suffix if present ("2024:06:01 12:00:00+09:00" → drop "+09:00")
    raw = raw[:19]
    try:
        return datetime.strptime(raw, _EXIF_DATE_FMT)
    except ValueError:
        return None


_EXIF_CHUNK = 500  # files per exiftool call — avoids memory/command-line limits


def batch_read_dates(
    paths: list[Path],
    et: ExiftoolProcess,
    chunk_size: int = _EXIF_CHUNK,
) -> dict[Path, Optional[datetime]]:
    """Return {path: DateTimeOriginal} for all paths, chunked to avoid limits.

    Falls back to CreateDate / QuickTime:CreateDate when DateTimeOriginal is absent.
    Processes paths in chunks of chunk_size to keep each exiftool call manageable.
    """
    if not paths:
        return {}

    result: dict[Path, Optional[datetime]] = {}
    for offset in range(0, len(paths), chunk_size):
        chunk = paths[offset: offset + chunk_size]
        result.update(_read_chunk(chunk, et))
    return result


# JSON keys under ``-j -G`` (group-0 prefixed). Tried in order: prefer
# DateTimeOriginal (EXIF first, XMP fallback for PNG/GIF/WebP that carry
# date in XMP since some pipelines don't write EXIF for those formats),
# then CreateDate, then QuickTime:CreateDate (videos). Centralising the
# key strings here makes typos visible at module load.
_JSON_DATE_KEYS = (
    "EXIF:DateTimeOriginal",
    "XMP:DateTimeOriginal",
    "EXIF:CreateDate",
    "XMP:CreateDate",
    "QuickTime:CreateDate",
)


# ── Extended batch for scoring system (#187) ───────────────────────────────
#
# The functions below extract a richer set of tags than ``batch_read_dates``:
# GPS, XMP provenance, and a census tag count needed by the scorer.
# (``XMP:Rating`` is queried as a census-completeness tag only — its value
# was extracted through #786, found to have no consumer, and dropped.)
# ``-fast`` is *not* used because GPS and XMP segments live past the
# first IFD block that ``-fast`` would stop at. Latency cost on JPEG is ~3-5×
# higher per file; for a one-time scan this is acceptable for the precision
# gain.
#
# ``batch_read_dates`` is kept for backward compatibility with callers that
# only need dates. The scan pipeline (PR 4) switches to ``batch_read_extracts``.


# Census tags counted toward ``exif_tag_count``. Counting from the union
# of image + video censuses keeps the extraction file-type-agnostic; the
# scorer (PR 3) normalises the count against the appropriate baseline
# (image=16, video=9) when computing the EXIF-completeness sub-score.
_CENSUS_TAGS: frozenset = frozenset({
    # Image (EXIF/XMP namespace)
    "EXIF:DateTimeOriginal", "EXIF:Make", "EXIF:Model", "EXIF:ISO",
    "EXIF:FocalLength", "EXIF:ExposureTime", "EXIF:FNumber", "EXIF:Flash",
    "EXIF:Orientation", "EXIF:Software", "EXIF:LensModel",
    "EXIF:GPSLatitude", "EXIF:ColorSpace", "EXIF:WhiteBalance",
    "XMP:Rating", "XMP:Subject",
    # Video (QuickTime namespace)
    "QuickTime:CreateDate", "QuickTime:Duration", "QuickTime:VideoFrameRate",
    "QuickTime:ImageWidth", "QuickTime:ImageHeight",
    "QuickTime:AudioChannels", "QuickTime:AudioSampleRate",
    "QuickTime:CompressorName", "QuickTime:GPSCoordinates",
})

# Tags that, if present in the record, mark GPS as available.
_GPS_TAGS: tuple[str, ...] = (
    "EXIF:GPSLatitude",
    "EXIF:GPSLongitude",
    "QuickTime:GPSCoordinates",
)

# Tags that, if present, indicate the file is a derivative (Photoshop /
# Lightroom export, etc.). Under ``-G`` (group-0) the xmpMM:DerivedFrom
# tag surfaces under the ``XMP:`` group-0 prefix.
_XMP_DERIVED_TAGS: tuple[str, ...] = (
    "XMP:DerivedFrom",
    "XMP-xmpMM:DerivedFrom",   # in case caller uses -G1 / -G:1 in the future
)

# #820 — sub-second and UTC-offset companions of DateTimeOriginal, under the
# ``-G`` group-0 form. Deliberately NOT in ``_CENSUS_TAGS``: adding them there
# would raise ``exif_tag_count`` for every re-scanned file and therefore move
# every composite score, which is a scoring change this issue is not.
_SUBSEC_TAG = "EXIF:SubSecTimeOriginal"
_OFFSET_TAG = "EXIF:OffsetTimeOriginal"


def camera_text(make, model) -> Optional[str]:
    """One comparable name for the camera that took a picture, or None.

    A file without a model names no camera: a make alone covers every body of
    that brand. Case and padding are dropped, so the exiftool and the PIL
    reading of one body compare equal. ``str`` because exiftool's JSON types a
    model such as ``2000`` as an int."""
    name, maker = (
        " ".join(str(v if v is not None else "").replace("\x00", " ").split()).casefold()
        for v in (model, make)
    )
    return f"{maker}|{name}" if name else None


def _subsec_text(raw) -> Optional[str]:
    """Normalise a sub-second / offset tag value to its stored TEXT form.

    ``str`` rather than ``isinstance(raw, str)``, because exiftool's ``-j``
    JSON types these two tags INCONSISTENTLY: measured over 824 real dated
    files on the user's NAS, ``SubSecTimeOriginal`` came back as a JSON
    **int** 728 times (e.g. ``414``) and as a **str** only for the 96 values
    carrying a leading zero (e.g. ``'087'``), which JSON cannot express as a
    number. A ``isinstance(..., str)`` guard would silently drop 88 % of
    them. ``str()`` is lossless in both directions — exiftool quotes exactly
    the values whose leading zeros would otherwise be lost.

    Leading zeros are load-bearing: ``"05"`` is 50 ms, ``"5"`` is 500 ms, so
    the digits are stored verbatim as text and never coerced to a number.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


# GROUPING 10 (G1) — Apple's device-written capture identity. A Live Photo
# still and its video carry the same UUID; nothing else in the file does.
# Under ``-G`` the QuickTime Keys atom surfaces as ``QuickTime:ContentIdentifier``
# (MOV/MP4) and the Apple MakerNote as ``MakerNotes:ContentIdentifier``
# (HEIC and JPEG stills). ``MakerNotes:MediaGroupUUID`` is the older exiftool
# name for the same MakerNote tag and is the third fallback. Deliberately NOT
# in ``_CENSUS_TAGS``, for the same reason as ``_SUBSEC_TAG`` above.
_CONTENT_ID_KEYS: tuple[str, ...] = (
    "QuickTime:ContentIdentifier",
    "MakerNotes:ContentIdentifier",
    "MakerNotes:MediaGroupUUID",
)


def _content_id_text(raw) -> Optional[str]:
    """Normalise a ContentIdentifier value to the upper-cased TEXT form.

    Upper-cased because Apple writes the UUID in one case on the still and may
    write it in the other on the video; equality is the pairing test, so the
    case must not decide it. Empty and missing both give None: a missing
    identity is no evidence, never a match.
    """
    if raw is None:
        return None
    text = str(raw).strip().upper()
    return text or None


# The Apple MakerNote (ExifIFD tag 0x927C): the literal ``Apple iOS\0``, two
# version bytes, a byte-order mark, then a plain IFD whose value offsets count
# from the start of the note. Tag 0x0011 is the ContentIdentifier that exiftool
# prints as ``MakerNotes:ContentIdentifier``.
_EXIF_MAKER_NOTE_TAG = 0x927C
_APPLE_MAKER_NOTE_PREFIX = b"Apple iOS\x00"
_APPLE_CONTENT_ID_TAG = 0x0011
_TIFF_ASCII = 2


def apple_maker_note_content_id(maker_note) -> Optional[str]:
    """Return the ContentIdentifier inside an Apple MakerNote, or None.

    Lets a JPEG Live still give up its identity during the in-memory pass, so
    it needs no exiftool round trip. Anything that is not a well-formed Apple
    note, or that has no ASCII tag 0x0011, gives None. Parity with exiftool was
    checked on a real library: 32 of 32 JPEG stills that carry an identifier
    and 300 of 300 that do not.
    """
    if not isinstance(maker_note, (bytes, bytearray)):
        return None
    note = bytes(maker_note)
    if not note.startswith(_APPLE_MAKER_NOTE_PREFIX) or len(note) < 16:
        return None
    order = {b"MM": "big", b"II": "little"}.get(note[12:14])
    if order is None:
        return None
    count = int.from_bytes(note[14:16], order)
    for index in range(count):
        at = 16 + 12 * index
        if at + 12 > len(note):
            return None
        if int.from_bytes(note[at:at + 2], order) != _APPLE_CONTENT_ID_TAG:
            continue
        kind = int.from_bytes(note[at + 2:at + 4], order)
        length = int.from_bytes(note[at + 4:at + 8], order)
        if kind != _TIFF_ASCII or length == 0:
            return None
        start = at + 8 if length <= 4 else int.from_bytes(note[at + 8:at + 12], order)
        raw = note[start:start + length]
        if len(raw) < length:
            return None
        return _content_id_text(raw.split(b"\x00", 1)[0].decode("ascii", "replace"))
    return None


# ── In-memory JPEG extraction (#786) ───────────────────────────────────────
#
# Ports the scoring signals above to an already-open PIL Image (the
# hasher's hash-stage decode, scanner/hasher.py) so JPEG never needs the
# exiftool subprocess round-trip at all — the exiftool pass costs 1.9-8x
# the hash read (docs/audits/nas-probe-results-2026-07.md). Must be called
# BEFORE the caller's ``img.convert()`` — that produces a new image with
# no EXIF, same constraint as ``_raw_exif_date`` in hasher.py.
#
# Parity with exiftool is verified against real fixtures in
# tests/test_scanner_exif.py (see docs/testing.md's scanner/exif.py row)
# — this is NOT a from-scratch reimplementation of exiftool's parser, it
# is a narrow port of exactly the tags ``_read_extract_chunk`` queries,
# checked in the same fallback order.

_EXIF_IFD = 0x8769
_GPS_IFD = 0x8825

# name -> numeric PIL tag id for the 14 image-EXIF census tags (all of
# _CENSUS_TAGS except XMP:Rating / XMP:Subject, which live in the XMP
# packet and are checked separately). Real cameras write these into the
# ExifIFD sub-block (0x8769); some tools (incl. this repo's own
# qa/sandbox generators) write directly onto the main IFD — exiftool's
# ``-G`` grouping reports both as ``EXIF:...`` regardless of physical
# placement, so parity requires checking both locations too (see
# ``_pil_tag_present``).
_PIL_CENSUS_TAG_IDS: dict[str, int] = {
    "EXIF:DateTimeOriginal": 36867,
    "EXIF:Make": 271,
    "EXIF:Model": 272,
    "EXIF:ISO": 34855,
    "EXIF:FocalLength": 37386,
    "EXIF:ExposureTime": 33434,
    "EXIF:FNumber": 33437,
    "EXIF:Flash": 37385,
    "EXIF:Orientation": 274,
    "EXIF:Software": 305,
    "EXIF:LensModel": 42036,
    "EXIF:ColorSpace": 40961,
    "EXIF:WhiteBalance": 41987,
}

# CreateDate (36868) is deliberately NOT in _PIL_CENSUS_TAG_IDS — same
# non-double-credit rule as the exiftool path (_CENSUS_TAGS excludes it
# too; it's in the date fallback chain, not the completeness census).
# Reuse the census dict's DateTimeOriginal entry as the single source of
# truth for that tag id rather than repeating the literal.
_EXIF_DATE_TIME_ORIGINAL_TAG = _PIL_CENSUS_TAG_IDS["EXIF:DateTimeOriginal"]
_EXIF_CREATE_DATE_TAG = 36868

# #820 — the PIL-side twins of _SUBSEC_TAG / _OFFSET_TAG, by numeric id:
# SubSecTimeOriginal 0x9291 (37521) and OffsetTimeOriginal 0x9011 (36881).
# Both are ExifIFD (0x8769) tags on real cameras, so they are read through
# _pil_tag_value's ExifIFD-then-IFD0 fallback for the same reason the census
# tags are. Kept OUT of _PIL_CENSUS_TAG_IDS to match the exiftool side:
# counting them would move exif_tag_count and every score with it.
_EXIF_SUBSEC_TIME_ORIGINAL_TAG = 0x9291
_EXIF_OFFSET_TIME_ORIGINAL_TAG = 0x9011


def _pil_tag_present(exif, exif_ifd, tag_id: int) -> bool:
    """True if ``tag_id`` is set on either the ExifIFD sub-block or IFD0."""
    return exif_ifd.get(tag_id) is not None or exif.get(tag_id) is not None


def _pil_tag_value(exif, exif_ifd, tag_id: int):
    """Return ``tag_id``'s raw value from the ExifIFD sub-block, or IFD0
    if absent there — same both-locations check as ``_pil_tag_present``,
    but returning the value instead of a presence flag."""
    raw = exif_ifd.get(tag_id)
    if raw is None:
        raw = exif.get(tag_id)
    return raw


def _xmp_has_local_name(xmp_bytes: Optional[bytes], local_name: str) -> bool:
    """True if the XMP packet has an element or attribute whose
    namespace-stripped local name matches ``local_name`` (e.g.
    ``"DerivedFrom"`` for ``xmpMM:DerivedFrom``, present either as a
    nested element or — the compact/common Lightroom form, verified
    against real exiftool output — an attribute on ``rdf:Description``).

    Tries a real XML parse first (handles both forms correctly regardless
    of namespace prefix). Falls back to a bounded substring search if the
    packet doesn't parse (some tools emit non-well-formed XMP fragments;
    a raw-bytes search still catches the common case rather than losing
    the signal entirely).
    """
    if not xmp_bytes:
        return False
    try:
        root = ET.fromstring(xmp_bytes)
    except (ET.ParseError, ValueError, LookupError):  # the last two: odd encoding=
        return local_name.encode("ascii", "ignore") in xmp_bytes
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == local_name:
            return True
        for attr in elem.attrib:
            if attr.rsplit("}", 1)[-1] == local_name:
                return True
    return False


def _xmp_tag_value(xmp_bytes: Optional[bytes], local_name: str) -> Optional[str]:
    """Return the text/attribute value of the XMP element or attribute
    whose namespace-stripped local name matches ``local_name`` (e.g.
    ``"DateTimeOriginal"`` for ``exif:DateTimeOriginal``), or ``None`` if
    absent or unparseable.

    Real XML parse only — unlike ``_xmp_has_local_name`` there's no
    meaningful substring fallback for an extracted VALUE (a truncated
    packet's malformed tail could hand back garbage instead of a real
    date); a parse failure here just means "no XMP date", the same
    outcome exiftool would report if its own XMP parser choked on the
    same malformed packet.
    """
    if not xmp_bytes:
        return None
    try:
        root = ET.fromstring(xmp_bytes)
    except (ET.ParseError, ValueError, LookupError):  # the last two: odd encoding=
        return None
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == local_name:
            if elem.text and elem.text.strip():
                return elem.text.strip()
        for attr, value in elem.attrib.items():
            if attr.rsplit("}", 1)[-1] == local_name:
                return value
    return None


def _xmp_date_string(xmp_bytes: Optional[bytes], local_name: str) -> Optional[str]:
    """Return the XMP date value for ``local_name`` (e.g.
    ``"DateTimeOriginal"``, ``"CreateDate"``) converted to the EXIF
    colon-separated format ``parse_exif_date`` expects, or ``None``.

    XMP dates are ISO-8601 (``"2024-07-15T10:30:00[.sss][+-HH:MM|Z]"``);
    exiftool's own ``-j -G`` output normalises them to the same
    ``"YYYY:MM:DD HH:MM:SS..."`` shape EXIF dates use (verified live) —
    converting here means XMP dates get IDENTICAL sentinel / timezone /
    subsecond handling via the same ``parse_exif_date`` call, instead of
    a second parser with its own edge cases to get right.
    """
    raw = _xmp_tag_value(xmp_bytes, local_name)
    if raw is None or len(raw) < 11:
        return raw
    date_part = raw[:10].replace("-", ":")
    sep = " " if raw[10] == "T" else raw[10]
    return date_part + sep + raw[11:]


def extract_pil_scoring_signals(img: "Image.Image") -> dict:
    """Extract the scoring-system signals from an already-open PIL Image.

    Mirrors ``_record_to_extract``'s exiftool-based signals for JPEG:
    ``exif_date``/``exif_date_tag`` (fallback chain), ``exif_tag_count``
    (census tags present), ``gps_present``, ``xmp_derived``, plus #820's
    ``subsec_time_original`` / ``offset_time_original``. Returns a
    dict (not a MediaExtract) — the caller (``scan_runner._route_outcome``)
    layers these onto a ``HashResult.to_media_extract()`` base.
    """
    try:
        exif = img.getexif()
    except Exception:  # pylint: disable=broad-exception-caught
        # A malformed base EXIF IFD can make getexif() raise (SyntaxError /
        # struct.error) on an otherwise-decodable image. Degrade to no EXIF
        # rather than letting it bubble up to compute_from_bytes' broad
        # except, which would turn the file into a HashFailure and drop it
        # from the manifest entirely. {} is interface-compatible: the guarded
        # get_ifd() below raises AttributeError -> {} , and _pil_tag_value
        # uses .get() (#793).
        exif = {}
    try:
        exif_ifd = exif.get_ifd(_EXIF_IFD)
    except Exception:  # pylint: disable=broad-exception-caught
        exif_ifd = {}
    try:
        gps_ifd = exif.get_ifd(_GPS_IFD)
    except Exception:  # pylint: disable=broad-exception-caught
        gps_ifd = {}

    xmp_bytes = img.info.get("xmp")

    # Date fallback chain — EXACT precedence order as _JSON_DATE_KEYS' EXIF
    # portion (QuickTime doesn't apply to a JPEG still): EXIF:DateTimeOriginal
    # -> XMP:DateTimeOriginal -> EXIF:CreateDate -> XMP:CreateDate. Missing
    # the XMP fallbacks would silently lose shot_date for any JPEG whose date
    # lives only in XMP (e.g. some editing pipelines write XMP but not EXIF).
    _date_candidates: tuple[tuple[str, Optional[str]], ...] = (
        ("EXIF:DateTimeOriginal", _pil_tag_value(exif, exif_ifd, _EXIF_DATE_TIME_ORIGINAL_TAG)),
        ("XMP:DateTimeOriginal", _xmp_date_string(xmp_bytes, "DateTimeOriginal")),
        ("EXIF:CreateDate", _pil_tag_value(exif, exif_ifd, _EXIF_CREATE_DATE_TAG)),
        ("XMP:CreateDate", _xmp_date_string(xmp_bytes, "CreateDate")),
    )
    exif_date: Optional[datetime] = None
    exif_date_tag: Optional[str] = None
    for tag_name, raw in _date_candidates:
        if not isinstance(raw, str) or not raw:
            continue
        parsed = parse_exif_date(raw)
        if parsed is not None:
            exif_date = parsed
            exif_date_tag = tag_name
            break

    gps_present = gps_ifd.get(2) is not None or gps_ifd.get(4) is not None

    xmp_derived = _xmp_has_local_name(xmp_bytes, "DerivedFrom")
    xmp_rating_present = _xmp_has_local_name(xmp_bytes, "Rating")
    xmp_subject_present = _xmp_has_local_name(xmp_bytes, "subject")

    exif_tag_count = sum(
        1 for tag_id in _PIL_CENSUS_TAG_IDS.values()
        if _pil_tag_present(exif, exif_ifd, tag_id)
    )
    # NOTE: exiftool's own census counts EXIF:GPSLatitude presence
    # specifically (_CENSUS_TAGS has only "EXIF:GPSLatitude", not
    # longitude); this reuses gps_present (latitude-OR-longitude) as a
    # one-tag stand-in instead. Deliberate, not a bug — real camera GPS
    # always writes both together, so the two conditions never actually
    # diverge in practice, and gps_present already needs computing anyway.
    if gps_present:
        exif_tag_count += 1
    if xmp_rating_present:
        exif_tag_count += 1
    if xmp_subject_present:
        exif_tag_count += 1

    return {
        "exif_date": exif_date,
        "exif_date_tag": exif_date_tag,
        "exif_tag_count": exif_tag_count,
        "gps_present": gps_present,
        "xmp_derived": xmp_derived,
        # #820 — same two fields the exiftool path emits, so a JPEG (56 % of
        # the library, which never reaches exiftool since #786) is not the one
        # format missing sub-second ordering.
        "subsec_time_original": _subsec_text(
            _pil_tag_value(exif, exif_ifd, _EXIF_SUBSEC_TIME_ORIGINAL_TAG)
        ),
        "offset_time_original": _subsec_text(
            _pil_tag_value(exif, exif_ifd, _EXIF_OFFSET_TIME_ORIGINAL_TAG)
        ),
        # GROUPING 18 follow-up: a JPEG Live still's identity, read here so the
        # file never needs exiftool to pair with its video.
        "content_identifier": apple_maker_note_content_id(
            exif_ifd.get(_EXIF_MAKER_NOTE_TAG)
        ),
        "camera": camera_text(
            _pil_tag_value(exif, exif_ifd, _PIL_CENSUS_TAG_IDS["EXIF:Make"]),
            _pil_tag_value(exif, exif_ifd, _PIL_CENSUS_TAG_IDS["EXIF:Model"]),
        ),
    }


def batch_read_extracts(
    paths: list[Path],
    et: "ExiftoolProcess",
    chunk_size: int = _EXIF_CHUNK,
) -> dict[Path, "MediaExtract"]:
    """Return {path: MediaExtract} populated with EXIF-side scoring signals.

    For each path the returned ``MediaExtract`` carries:
    * ``exif_date`` and ``exif_date_tag`` — parsed date + which exiftool
      tag produced it (e.g. ``"EXIF:DateTimeOriginal"``).
    * ``exif_tag_count`` — count of census tags present.
    * ``gps_present`` — True if any GPS tag is present, else False
      (*never None* after this function runs; that is the silent-dropout
      regression contract).
    * ``xmp_derived`` — True if ``xmpMM:DerivedFrom`` is present, else False.
    * ``subsec_time_original`` / ``offset_time_original`` — #820, the
      sub-second digits and UTC offset of ``DateTimeOriginal`` as text
      (``None`` when the tag is absent). ``exif_date`` itself stays
      second-resolution; these are the companion columns, not a new format.
    * ``extracted_by = {"exiftool"}``.

    ``XMP:Rating`` is still queried (it's one of the ``_CENSUS_TAGS``
    completeness signals) but its *value* is no longer extracted — #786
    removed the dead ``xmp_rating`` field (parsed since #187 but never
    consumed: no manifest column, no scoring weight, no API surface).

    Paths that exiftool fails to return a record for still receive a
    ``MediaExtract`` with ``extracted_by={"exiftool"}`` and
    ``extraction_errors`` describing the missing record — they are *not*
    silently absent from the result dict. Downstream scoring treats the
    missing values as 'no signal'.
    """
    if not paths:
        return {}

    from scanner.media_extract import MediaExtract  # local import — avoid cycle

    result: dict[Path, MediaExtract] = {}
    for offset in range(0, len(paths), chunk_size):
        chunk = paths[offset: offset + chunk_size]
        result.update(_read_extract_chunk(chunk, et))
    return result


def _read_extract_chunk(
    paths: list[Path], et: "ExiftoolProcess"
) -> dict[Path, "MediaExtract"]:
    """Single ``-stay_open`` exiftool call for one chunk of paths.

    Tag selectors cover the scoring-system signals plus the existing date
    fallback chain. ``-fast`` is intentionally absent — GPS and XMP tags
    live in segments past the first IFD that ``-fast`` would skip
    (verified live against ``qa/sandbox/`` GPS-tagged JPEGs during #187
    research).
    """
    args = [
        "-j", "-G",
        # Date fallback chain (same as batch_read_dates).
        "-DateTimeOriginal", "-CreateDate", "-QuickTime:CreateDate",
        # GPS presence.
        "-GPSLatitude", "-GPSLongitude", "-QuickTime:GPSCoordinates",
        # XMP provenance and user metadata.
        "-XMP-xmpMM:DerivedFrom",
        "-XMP:Rating", "-XMP:Subject",
        # Image census (the rest of the 16-tag image baseline).
        "-EXIF:Make", "-EXIF:Model", "-EXIF:ISO", "-EXIF:FocalLength",
        "-EXIF:ExposureTime", "-EXIF:FNumber", "-EXIF:Flash",
        "-EXIF:Orientation", "-EXIF:Software", "-EXIF:LensModel",
        "-EXIF:ColorSpace", "-EXIF:WhiteBalance",
        # Sub-second + timezone for DateTimeOriginal (#820). NOT census
        # tags — see _SUBSEC_TAG / _OFFSET_TAG below.
        "-EXIF:SubSecTimeOriginal", "-EXIF:OffsetTimeOriginal",
        # Video census (QuickTime:CreateDate already in date chain above).
        "-QuickTime:Duration", "-QuickTime:VideoFrameRate",
        "-QuickTime:ImageWidth", "-QuickTime:ImageHeight",
        "-QuickTime:AudioChannels", "-QuickTime:AudioSampleRate",
        "-QuickTime:CompressorName",
        # GROUPING 10 (G1) — Live Photo pairing identity; see _CONTENT_ID_KEYS.
        # Group left unqualified so the QuickTime and MakerNote keys both return.
        "-ContentIdentifier", "-MediaGroupUUID",
        # Says that the file could not be read. Else it looks like one without any tag.
        "-Error",
        # NB: NO -fast here.
    ]
    records = _execute_in_batches(et, args, paths)
    return extracts_from_records(paths, records)


def extracts_from_records(
    paths: list[Path], records: list[dict],
) -> dict[Path, "MediaExtract"]:
    """Bind exiftool JSON ``records`` to ``paths`` by ``SourceFile`` and build
    one MediaExtract per path. A path with no record gets a partial extract
    whose ``extraction_errors`` says so. Split out so a resumed batch can turn
    the records read before a wedge into extracts."""
    from scanner.media_extract import MediaExtract  # local import — avoid cycle

    by_path: dict[Path, dict] = {}
    for rec in records:
        src = rec.get("SourceFile")
        if isinstance(src, str):
            by_path[Path(src)] = rec

    result: dict[Path, MediaExtract] = {}
    for path in paths:
        rec = by_path.get(Path(str(path)))
        if rec is None:
            # File missing from output — emit a partial that documents the
            # exiftool pass ran (so the consumer knows we didn't forget)
            # but no signals were captured. extraction_errors records why.
            result[path] = MediaExtract(
                path=path,
                extracted_by={"exiftool"},
                extraction_errors=[
                    f"exiftool returned no record for SourceFile={path}"
                ],
            )
            continue
        result[path] = _record_to_extract(path, rec)

    return result


def _record_to_extract(path: Path, rec: dict) -> "MediaExtract":
    """Build a partial MediaExtract from one exiftool JSON record."""
    from scanner.media_extract import MediaExtract

    # Date with source-tag provenance — record which tag produced it so
    # the date_provenance scorer (PR 3) can weigh DateTimeOriginal vs.
    # CreateDate fallback differently if it wants.
    exif_date: Optional[datetime] = None
    exif_date_tag: Optional[str] = None
    for key in _JSON_DATE_KEYS:
        v = rec.get(key)
        if not isinstance(v, str) or not v:
            continue
        parsed = parse_exif_date(v)
        if parsed is not None:
            exif_date = parsed
            exif_date_tag = key
            break

    # GPS — explicit True/False (never None) so downstream callers can
    # tell "exiftool checked and there's no GPS" from "exiftool didn't run."
    gps_present: bool = any(rec.get(t) is not None for t in _GPS_TAGS)

    # XMP DerivedFrom — same explicit-True/False contract.
    xmp_derived: bool = any(rec.get(t) is not None for t in _XMP_DERIVED_TAGS)

    # Census tag count — count any present tag in the union of image +
    # video censuses. The scorer normalises against the appropriate
    # baseline per file_type.
    exif_tag_count = sum(1 for tag in _CENSUS_TAGS if rec.get(tag) is not None)

    # GROUPING 10 (G1) — first present key wins; QuickTime precedes MakerNotes.
    content_identifier: Optional[str] = None
    for key in _CONTENT_ID_KEYS:
        content_identifier = _content_id_text(rec.get(key))
        if content_identifier is not None:
            break

    return MediaExtract(
        path=path,
        exif_date=exif_date,
        exif_date_tag=exif_date_tag,
        exif_tag_count=exif_tag_count,
        gps_present=gps_present,
        xmp_derived=xmp_derived,
        # #820 — kept beside exif_date rather than folded into it: shot_date
        # stays second-resolution (parse_exif_date's 19-char slice is
        # deliberate and unchanged), and consumers that need ordering inside
        # a burst combine the two columns.
        subsec_time_original=_subsec_text(rec.get(_SUBSEC_TAG)),
        offset_time_original=_subsec_text(rec.get(_OFFSET_TAG)),
        content_identifier=content_identifier,
        camera=camera_text(rec.get("EXIF:Make"), rec.get("EXIF:Model")),
        extracted_by={"exiftool"},
        extraction_errors=[str(rec["ExifTool:Error"])] if "ExifTool:Error" in rec else [],
    )


def _read_chunk(paths: list[Path], et: ExiftoolProcess) -> dict[Path, Optional[datetime]]:
    # ``-j -G``: JSON output with group-0-prefixed keys. Each record carries
    # its own ``SourceFile`` field, so records bind to paths by identity
    # (Path equality) rather than position. This structurally eliminates the
    # drift bug class that the previous ``-s3 -f`` line-positional parser
    # had — see photo-manager#145 and google-album-metadata#5.
    #
    # ``-fast``: stop scanning after the first EXIF/metadata block — date
    # tags are always there for camera files, so this is safe and avoids
    # reading whole files over NAS. (MOV/MP4 with moov atom at file end
    # may lose their ``QuickTime:CreateDate`` under ``-fast``; they fall
    # back to CreateDate which is usually present anyway.)
    #
    # No ``-f``: under ``-j``, missing tags are absent from the record
    # (no ``-`` placeholder), which is cleaner than the sentinel.
    args = ["-j", "-G",
            "-DateTimeOriginal", "-CreateDate", "-QuickTime:CreateDate",
            "-fast"]
    records = _execute_in_batches(et, args, paths)

    # Bind records to input paths by ``SourceFile``. ``pathlib`` normalises
    # forward/back slashes on Windows so dict equality holds regardless of
    # which separator exiftool emitted in its JSON output.
    by_path: dict[Path, dict] = {}
    for rec in records:
        src = rec.get("SourceFile")
        if isinstance(src, str):
            by_path[Path(src)] = rec

    result: dict[Path, Optional[datetime]] = {}
    for path in paths:
        rec = by_path.get(Path(str(path)))
        if rec is None:
            # Record missing (file not scanned, ghost-binding, etc.) →
            # None. Position-independence means a missing file at index N
            # does NOT cause every later file to drift.
            result[path] = None
            continue
        chosen: Optional[datetime] = None
        for key in _JSON_DATE_KEYS:
            v = rec.get(key)
            if not isinstance(v, str) or not v:
                continue
            parsed = parse_exif_date(v)
            if parsed is not None:
                chosen = parsed
                break
        result[path] = chosen

    return result
