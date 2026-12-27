"""Name the photos that are the kept picture, saved again.

An online album or an app that saves a photo again changes every pixel a little. The
scan sees that the two look the same but cannot prove it, so the group asks for a look.
This step decodes such a file and the one that stays, and checks block by block whether
the first can have been saved from the second (:mod:`scanner.saved_again`). A file that
passes gets that as its reason. The scan never marks it: "Keep best" offers it, and the
user decides. Only these few files are read again.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core.services.auto_select import call_saved_again, saved_again_candidates
from core.services.auto_select_rules import RuleToggles
from scanner.dedup import ManifestRow
from scanner.saved_again import is_saved_from

# Two full-size pictures are in memory per worker.
_WORKERS = 4


def name_saved_again(
    rows: list[ManifestRow],
    *,
    confirm_below: str,
    rules: RuleToggles,
    cancelled: Callable[[], bool] = lambda: False,
    starting: Callable[[int], None] = lambda count: None,
) -> tuple[int, set[str], set[str]]:
    """Name every photo that was saved from the best file of its picture.

    ``starting`` hears how many files will be read, before the first one. Returns how
    many were looked at, the paths that were named, and the paths of the best files that
    are no longer in doubt. Once ``cancelled()``, nothing more is read or changed."""
    candidates = saved_again_candidates(rows, confirm_below=confirm_below, rules=rules)
    if not candidates:
        return 0, set(), set()
    starting(len(candidates))

    def confirmed(candidate: tuple[ManifestRow, ManifestRow]) -> bool:
        copy, kept = candidate
        return not cancelled() and is_saved_from(Path(kept.source_path), Path(copy.source_path))

    with ThreadPoolExecutor(_WORKERS) as pool:
        verdicts = list(pool.map(confirmed, candidates))
    named, sure = set(), set()
    if cancelled():
        return len(candidates), named, sure
    for (copy, kept), same in zip(candidates, verdicts, strict=True):
        if not same:
            continue
        call_saved_again(copy, kept)
        if kept.match_confidence is None:
            sure.add(kept.source_path)
        named.add(copy.source_path)
    return len(candidates), named, sure
