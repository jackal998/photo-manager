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

from core.app_service.pair_answers import Pair, ask_about
from core.services.auto_select import SMALLER_COPY_REASON, reduced_copy_candidates
from scanner.dedup import ManifestRow
from scanner.small_copy import is_reduced_copy

REASON = SMALLER_COPY_REASON


def name_reduced_copies(
    rows: list[ManifestRow],
    cancelled: Callable[[], bool] = lambda: False,
    starting: Callable[[int], None] = lambda count: None,
    known: dict[Pair, int] | None = None,
) -> tuple[int, int]:
    """Write the reason of every row that looks like a reduced copy.

    ``starting`` and ``known`` as in :func:`~core.app_service.pair_answers.ask_about`.
    Returns ``(looked at, named)``. Once ``cancelled()``, the rest is not read and stays as
    it was."""
    candidates = reduced_copy_candidates(rows)
    verdicts = ask_about(candidates, is_reduced_copy, cancelled, starting, known)
    for (copy, kept), same in zip(candidates, verdicts, strict=True):
        if same:
            copy.reason = REASON
            copy.copy_of = kept.source_path
    return len(candidates), sum(verdicts)
