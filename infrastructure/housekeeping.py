"""Removes the files the app made and no longer needs.

Runs once per start, on its own thread (``app/web/main.py``). Everything
removed here can be made again, except the deletion lines of old app logs,
which are moved to the delete records first. Delete records are never removed.
"""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
import re
import time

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
_CACHE_FILE = re.compile(r"[0-9a-f]{40}\.(jpg|mp4)")
_UNFINISHED_FILE = re.compile(r"[0-9a-f]{40}\.([0-9a-f]{32}|mp4)\.tmp")

# Before the delete CSVs existed (#505), a deletion was recorded only by this
# line in the app log.
_DELETION_LINE = b"Deleted file:"


def mark_used(path: Path) -> None:
    """Note that a cached file was used, at most one write a day. Windows does
    not reliably keep access times, so the modification time stands in."""
    try:
        if time.time() - path.stat().st_mtime > _DAY_S:
            os.utime(path)
    except OSError as exc:
        logger.debug("could not mark {} as used: {}", path, exc)


def trim_cache(root: Path, limit_bytes: int = CACHE_LIMIT_BYTES) -> int:
    """Remove unused, surplus and unfinished files under ``root``'s version
    folders. Returns the number of bytes freed. The newest file always stays:
    it is the one being shown."""
    now = time.time()
    files: list[tuple[float, int, Path]] = []
    freed = 0
    for path in root.glob("v[0-9]*/*"):
        try:
            info = path.stat()
        except OSError:
            continue
        if _CACHE_FILE.fullmatch(path.name):
            files.append((info.st_mtime, info.st_size, path))
        elif _UNFINISHED_FILE.fullmatch(path.name) and now - info.st_mtime > _DAY_S:
            freed += _remove(path, info.st_size)

    files.sort(key=lambda entry: entry[0], reverse=True)
    kept = 0
    for index, (used, size, path) in enumerate(files):
        unused = now - used > CACHE_UNUSED_DAYS * _DAY_S
        if index and (unused or kept + size > limit_bytes):
            freed += _remove(path, size)
        else:
            kept += size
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
        except OSError as exc:
            logger.warning("old log {} stays: {}", path, exc)
            continue
        freed += _remove(path, info.st_size)
    return freed


def _save_deletion_lines(log: Path, delete_log_dir: Path) -> None:
    with log.open("rb") as handle:
        lines = [line for line in handle if _DELETION_LINE in line]
    if lines:
        delete_log_dir.mkdir(parents=True, exist_ok=True)
        (delete_log_dir / f"from_{log.stem}.txt").write_bytes(b"".join(lines))


def _remove(path: Path, size: int) -> int:
    """Delete one file; one in use stays until the next start."""
    try:
        path.unlink()
    except OSError as exc:
        logger.debug("could not remove {}: {}", path, exc)
        return 0
    return size


def clean_up(*steps: Callable[[], int]) -> None:
    """Run every step; a failing one does not stop the others."""
    freed = 0
    for step in steps:
        try:
            freed += step()
        except OSError as exc:
            logger.warning("clean-up step failed: {}", exc)
    if freed:
        logger.info("Clean-up: removed {:.1f} MB of old cache and log files", freed / 1e6)
