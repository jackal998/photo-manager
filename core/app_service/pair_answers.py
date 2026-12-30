"""Ask one question about pairs of photos, and read no pair again whose answer is known.

Each pair is a file that may go and the one that stays. The answer depends on nothing but
the bytes of the two, so the one of an earlier scan is as good as a new one, while both files
are still what this scan has read.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path

from loguru import logger

from scanner.dedup import ManifestRow, local_time
from scanner.hasher import compute_sha256
from scanner.small_copy import NotCompared

# Two full-size pictures are in memory per worker.
_WORKERS = 4

# The bytes of the kept file and of the copy, each as its SHA-256.
Pair = tuple[str, str]


def ask_about(
    candidates: list[tuple[ManifestRow, ManifestRow]],
    is_so: Callable[[Path, Path], bool],
    cancelled: Callable[[], bool],
    starting: Callable[[int], None],
    known: dict[Pair, int] | None,
) -> list[bool]:
    """``is_so(kept, copy)`` for each ``(copy, kept)``, in their order.

    ``starting`` hears how many pairs will be read, before the first one. ``False`` for a
    pair that could not be compared, and for the rest once ``cancelled()``; neither is an
    answer to keep. ``known`` holds answers of earlier scans, 1 for yes. Afterwards it holds
    those that this scan asked for, and no others."""
    earlier, asked = dict(known or {}), {}
    if known is not None:
        known.clear()
    if not candidates:
        return []
    if to_read := sum(_pair(*candidate) not in earlier for candidate in candidates):
        starting(to_read)

    def answer(candidate: tuple[ManifestRow, ManifestRow]) -> bool:
        copy, kept = candidate
        pair = _pair(copy, kept)
        if pair in earlier and _looks_unchanged(copy) and _looks_unchanged(kept):
            asked[pair] = earlier[pair]
            return bool(earlier[pair])
        if cancelled():
            return False
        try:
            found = is_so(Path(kept.source_path), Path(copy.source_path))
        except NotCompared as error:
            logger.warning("Not compared, the next scan tries again: {}", error)
            return False
        if known is not None and _still_hold(kept, copy):
            asked[pair] = int(found)
        return found

    with ThreadPoolExecutor(_WORKERS) as pool:
        answers = list(pool.map(answer, candidates))
    if known is not None:
        known.update(asked)
    return answers


def _pair(copy: ManifestRow, kept: ManifestRow) -> Pair:
    return kept.source_hash, copy.source_hash


def _looks_unchanged(row: ManifestRow) -> bool:
    """By size and date. A file can be saved again while the scan runs, and nobody has opened
    this one since: only a comparison would see it."""
    try:
        seen = os.stat(row.source_path)
    except OSError:
        return False
    return (seen.st_size, local_time(seen.st_mtime_ns)) == (row.file_size_bytes, row.mtime)


def _still_hold(*rows: ManifestRow) -> bool:
    """The answer is for what was just compared. A file can have changed since the scan read
    it, on some drives without a sign (``scanner/file_stamp.py``)."""
    try:
        return all(compute_sha256(Path(row.source_path)) == row.source_hash for row in rows)
    except OSError:
        return False
