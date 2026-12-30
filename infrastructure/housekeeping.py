"""Removes the files the app made and no longer needs.

Runs once per start, on its own thread (``app/web/main.py``). Everything
removed here can be made again, except the deletion lines of old app logs,
which are moved to the delete records first. Delete records are never removed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import os
from pathlib import Path
import re
import time
import uuid
import zipfile

from loguru import logger

_DAY_S = 24 * 60 * 60
#: A cached picture or video that nobody opened for this long is removed. A
#: photo that was deleted or edited never asks for its old file again, so its
#: leftovers go the same way.
CACHE_UNUSED_DAYS = 30
#: Limit for each cache (about 55,000 thumbnails).
CACHE_LIMIT_BYTES = 2 * 1024**3
LOG_DAYS = 10

# The cache folders can be moved by a setting, possibly onto a folder with
# other files in it, so only names this app generates are ever touched.
_VERSION_FOLDER = re.compile(r"v\d+")
_CACHE_FILE = re.compile(r"[0-9a-f]{40}\.(jpg|mp4)")
_UNFINISHED_FILE = re.compile(r"[0-9a-f]{40}(\.[0-9a-f]{32}\.tmp|_tmp\.mp4)")

# Before the delete CSVs existed (#505), a deletion was recorded only by this
# line in the app log.
_DELETION_LINE = b"Deleted file:"


def mark_used(path: Path, last: float | None = None) -> None:
    """Note that a cached file was used, at most one write a day. Windows does
    not reliably keep access times, so the modification time stands in. ``last`` is that
    time when it is known, which saves a look at the disk."""
    try:
        if time.time() - (path.stat().st_mtime if last is None else last) > _DAY_S:
            os.utime(path)
    except OSError as exc:
        logger.debug("could not mark {} as used: {}", path, exc)


def is_cache_file(path: Path) -> bool:
    """Whether the name is one this app gives a finished cache file."""
    return _CACHE_FILE.fullmatch(path.name) is not None


def trim_cache(root: Path, limit_bytes: int = CACHE_LIMIT_BYTES) -> int:
    """Remove unused, surplus and unfinished files under ``root``'s version
    folders. Returns the number of bytes freed. The newest file always stays:
    it is the one being shown."""
    now = time.time()
    files: list[tuple[os.stat_result, Path]] = []
    freed = 0
    for path in root.glob("v*/*"):
        if not _VERSION_FOLDER.fullmatch(path.parent.name):
            continue
        try:
            info = path.stat()
        except OSError:
            continue
        if is_cache_file(path):
            files.append((info, path))
        elif _UNFINISHED_FILE.fullmatch(path.name) and now - info.st_mtime > _DAY_S:
            freed += _remove(path, info)

    files.sort(key=lambda entry: entry[0].st_mtime, reverse=True)
    kept = 0
    for index, (info, path) in enumerate(files):
        unused = now - info.st_mtime > CACHE_UNUSED_DAYS * _DAY_S
        if index and (unused or kept + info.st_size > limit_bytes):
            freed += _remove(path, info)
        else:
            kept += info.st_size
    return freed


def trim_logs(log_dir: Path, delete_log_dir: Path) -> int:
    """Remove app logs older than :data:`LOG_DAYS`. Returns the bytes freed."""
    oldest = time.time() - LOG_DAYS * _DAY_S
    freed = 0
    for path in log_dir.glob("app_*.log*"):
        try:
            info = path.stat()
            if info.st_mtime >= oldest:
                continue
            _save_deletion_lines(path, delete_log_dir)
        except Exception as exc:  # noqa: BLE001 - an odd zip raises several types
            logger.warning("old log {} stays: {!r}", path, exc)
            continue
        freed += _remove(path, info)
    return freed


def _save_deletion_lines(log: Path, delete_log_dir: Path) -> None:
    lines = [line for line in _log_lines(log) if _DELETION_LINE in line]
    if not lines:
        return
    delete_log_dir.mkdir(parents=True, exist_ok=True)
    target = delete_log_dir / f"from_{log.name}.txt"
    # Written beside the target first: a second app, or a full disk, must not
    # leave a saved record empty after its log is gone.
    part = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with part.open("wb") as handle:
            handle.write(b"".join(lines))
            handle.flush()
            os.fsync(handle.fileno())  # on disk before its log is deleted
        os.replace(part, target)
    except OSError:
        part.unlink(missing_ok=True)
        raise


def _log_lines(log: Path) -> Iterator[bytes]:
    """The lines of a log; a rotated one is a zip."""
    if log.suffix != ".zip":
        with log.open("rb") as handle:
            yield from handle
        return
    with zipfile.ZipFile(log) as archive:
        for name in archive.namelist():
            with archive.open(name) as member:
                yield from member


def _remove(path: Path, seen: os.stat_result) -> int:
    """Delete one file and return its size. One that is in use, or was used
    since ``seen`` was read, stays until the next start."""
    try:
        if path.stat().st_mtime_ns != seen.st_mtime_ns:
            return 0
        path.unlink()
    except OSError as exc:
        logger.debug("could not remove {}: {}", path, exc)
        return 0
    return seen.st_size


def clean_up(*steps: Callable[[], int]) -> None:
    """Run every step; a failing one does not stop the others."""
    freed = 0
    for step in steps:
        try:
            freed += step()
        except Exception as exc:  # noqa: BLE001 - cleaning up must never matter to the app
            logger.warning("clean-up step failed: {!r}", exc)
    if freed:
        logger.info("Clean-up: removed {:.1f} MB of old cache and log files", freed / 1e6)
