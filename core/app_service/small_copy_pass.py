"""Look closely at the undated, smaller copies before auto-select decides.

A picture sent through a messenger comes back smaller and without its date. The
scan groups it with the photo but calls it only similar, because small pictures
that look alike may still differ in a word or an amount. This step decodes such a
copy and the file that stays, and compares them block by block
(:mod:`scanner.small_copy`). A copy that passes becomes an ``EXACT`` row, so the
exact-copies rule (B3) decides about it. Only these few files are read again.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core.services.auto_select import reduced_copy_candidates
from scanner.dedup import ManifestRow
from scanner.small_copy import is_reduced_copy

# Two full-size pictures are in memory per worker.
_WORKERS = 4
REASON = "smaller copy of the kept picture, compared in full detail"


def confirm_reduced_copies(
    rows: list[ManifestRow],
    cancelled: Callable[[], bool] = lambda: False,
    starting: Callable[[int], None] = lambda count: None,
) -> tuple[int, int]:
    """Turn every confirmed reduced copy into an ``EXACT`` row.

    ``starting`` hears how many files will be read, before the first one. Returns ``(looked at, confirmed)``. Once ``cancelled()``, the rest is not read
    and stays as it was."""
    candidates = reduced_copy_candidates(rows)
    if not candidates:
        return 0, 0
    starting(len(candidates))

    def confirmed(candidate: tuple[ManifestRow, ManifestRow]) -> bool:
        copy, kept = candidate
        return not cancelled() and is_reduced_copy(Path(kept.source_path), Path(copy.source_path))

    with ThreadPoolExecutor(_WORKERS) as pool:
        verdicts = list(pool.map(confirmed, candidates))
    for (copy, _), same in zip(candidates, verdicts, strict=True):
        if same:
            copy.action, copy.match_confidence, copy.reason = "EXACT", "high", REASON
    return len(candidates), sum(verdicts)
