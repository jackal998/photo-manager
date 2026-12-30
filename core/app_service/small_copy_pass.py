"""Name the undated, smaller copies for the review.

A picture sent through a messenger comes back smaller and without its date. The
scan groups it with the photo but calls it only similar, because small pictures
that look alike may still differ in a word or an amount. This step decodes such a
copy and the file that stays, and compares them block by block
(:mod:`scanner.small_copy`). A copy that passes gets that as its reason, which the
review shows. It is a hint and marks nothing: the measure has a limit, and only a
file proven identical may be marked. Only these few files are read again, and the answer
for two files is kept for the next scan.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from loguru import logger

from core.services.auto_select import SMALLER_COPY_REASON, reduced_copy_candidates
from scanner.dedup import ManifestRow
from scanner.hasher import compute_sha256
from scanner.small_copy import NotCompared, is_reduced_copy

# Two full-size pictures are in memory per worker.
_WORKERS = 4
REASON = SMALLER_COPY_REASON

# The bytes of the kept file and of the copy, each as its SHA-256.
Pair = tuple[str, str]


def name_reduced_copies(
    rows: list[ManifestRow],
    cancelled: Callable[[], bool] = lambda: False,
    starting: Callable[[int], None] = lambda count: None,
    known: dict[Pair, int] | None = None,
) -> tuple[int, int]:
    """Write the reason of every row that looks like a reduced copy.

    ``starting`` hears how many files will be read, before the first one. Returns
    ``(looked at, named)``. Once ``cancelled()``, the rest is not read and stays as
    it was. ``known`` holds answers of earlier scans, 1 for a smaller copy. Afterwards it
    holds those that this scan asked for, and no others."""
    candidates = reduced_copy_candidates(rows)
    earlier, asked = dict(known or {}), {}
    if known is not None:
        known.clear()
    if not candidates:
        return 0, 0
    if to_read := sum(_pair(*candidate) not in earlier for candidate in candidates):
        starting(to_read)

    def confirmed(candidate: tuple[ManifestRow, ManifestRow]) -> bool:
        copy, kept = candidate
        pair = _pair(copy, kept)
        if pair in earlier:
            asked[pair] = earlier[pair]
            return bool(earlier[pair])
        if cancelled():
            return False
        try:
            same = is_reduced_copy(Path(kept.source_path), Path(copy.source_path))
        except NotCompared as error:
            logger.warning("Not compared, the next scan tries again: {}", error)
            return False
        if known is not None and _still_hold(kept, copy):
            asked[pair] = int(same)
        return same

    with ThreadPoolExecutor(_WORKERS) as pool:
        verdicts = list(pool.map(confirmed, candidates))
    for (copy, kept), same in zip(candidates, verdicts, strict=True):
        if same:
            copy.reason = REASON
            copy.copy_of = kept.source_path
    if known is not None:
        known.update(asked)
    return len(candidates), sum(verdicts)


def _pair(copy: ManifestRow, kept: ManifestRow) -> Pair:
    return kept.source_hash, copy.source_hash


def _still_hold(*rows: ManifestRow) -> bool:
    """The answer is for what was just compared. A file can have changed since the scan read
    it, on some drives without a sign (``scanner/file_stamp.py``)."""
    try:
        return all(compute_sha256(Path(row.source_path)) == row.source_hash for row in rows)
    except OSError:
        return False
