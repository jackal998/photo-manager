"""Name the photos that show exactly the same picture as the kept file.

The scan sees that two files look the same but cannot prove it from its small pictures,
so the group asks for a look. This step decodes such a file and the one that stays, and
compares every pixel (:mod:`scanner.same_pixels`). A file that is equal gets that as its
reason. The scan never marks it: "Keep best" offers it, and the user decides. Only these
few files are read again, and the answer for two files is kept for the next scan.
"""
from __future__ import annotations

from collections.abc import Callable

from core.app_service.pair_answers import Pair, ask_about
from core.services.auto_select import call_same_pixels, same_pixels_candidates
from scanner.dedup import ManifestRow
from scanner.same_pixels import show_the_same


def name_same_pixels(
    rows: list[ManifestRow],
    *,
    confirm_below: str,
    cancelled: Callable[[], bool] = lambda: False,
    starting: Callable[[int], None] = lambda count: None,
    known: dict[Pair, int] | None = None,
) -> tuple[int, set[str], set[str]]:
    """Name every photo that shows the same picture as the best file.

    ``starting`` and ``known`` as in :func:`~core.app_service.pair_answers.ask_about`.
    Returns how many were looked at, the paths that were named, and the paths of the best
    files that are no longer in doubt. Once ``cancelled()``, nothing more is read or
    changed."""
    candidates = same_pixels_candidates(rows, confirm_below=confirm_below)
    verdicts = ask_about(candidates, show_the_same, cancelled, starting, known)
    named, sure = set(), set()
    if cancelled():
        return len(candidates), named, sure
    for (copy, kept), same in zip(candidates, verdicts, strict=True):
        if not same:
            continue
        call_same_pixels(copy, kept)
        if kept.match_confidence is None:
            sure.add(kept.source_path)
        named.add(copy.source_path)
    return len(candidates), named, sure
