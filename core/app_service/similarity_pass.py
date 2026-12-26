"""The scan's last measuring step: how alike each grouped picture and its
group's Ref look.

Runs after grouping, scoring and auto-select, because the Ref the review
screen shows is picked from the columns those steps write
(:func:`core.app_service.review_view.pick_ref_winner`). The number is read
from the review thumbnail the hash pass made (``scanner.thumbnail``), so no
file is opened here.
"""
from __future__ import annotations

import io
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from functools import cache

from PIL import Image

from core.app_service.review_view import pick_ref_winner
from scanner.dedup import HashResult, ManifestRow
from scanner.look_alikes import look_alike_groups_of_scan
from scanner.similarity import Signature, percent, similarity


def _signature(hashed: HashResult | None) -> Signature | None:
    """The signature read from a row's thumbnail, or ``None`` when the
    thumbnail cannot be read back or decoded. Such a row gets no number."""
    if hashed is None or hashed.thumb is None:
        return None
    try:
        with Image.open(io.BytesIO(hashed.thumb.bytes())) as thumbnail:
            return Signature.from_image(thumbnail)
    except (OSError, ValueError, IndexError, RuntimeError):
        return None


def apply_similarity_to_rows(
    rows: Iterable[ManifestRow],
    hash_results: Iterable[HashResult],
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> int:
    """Set ``row.similarity`` on every grouped row that can be measured
    against its group's Ref; return how many rows were measured.

    The Ref of a measured group is stored as 100, and so is a row with the
    Ref's own bytes (no measurement needed); every other row is at most 99.
    So "the row shown as Ref carries 100" later means: the numbers of this
    group were taken against this very picture. Rows without a thumbnail
    (video, a picture that did not decode) and every row of a group whose
    Ref has no thumbnail keep ``None``.
    The look-alike groups inside a group (``infrastructure/list_settings.py``) get
    ``row.look_alike_similarity`` in the same way, each against its own Ref. The one that
    has the Ref of the whole group gets none: its numbers would be the same.
    Stops early, leaving the remaining groups unmeasured, once ``cancelled()``.
    ``progress`` hears how many of the grouped rows are dealt with, after each group.
    """
    hashed_by_path = {str(h.record.path): h for h in hash_results}
    rows = list(rows)
    stricter = look_alike_groups_of_scan(rows)
    groups: dict[str, list[tuple[ManifestRow, str]]] = defaultdict(list)
    for i, row in enumerate(rows):
        if row.group_id:
            part = stricter.get(i) or row.content_group_id or row.group_id
            groups[row.group_id].append((row, part))
    measured = done = 0
    total = sum(map(len, groups.values()))
    for members in groups.values():
        if cancelled():
            break
        progress(done, total)
        done += len(members)
        # Kept for the parts, so that no thumbnail is read twice.
        signature_of = cache(lambda path: _signature(hashed_by_path.get(path)))
        whole = [row for row, _ in members]
        ref = pick_ref_winner(whole)
        for row, number in _against(ref, whole, signature_of):
            row.similarity = number
            measured += row is not ref
        parts: dict[str, list[ManifestRow]] = defaultdict(list)
        for row, part in members:
            parts[part].append(row)
        for files in parts.values():
            part_ref = pick_ref_winner(files)
            if len(files) == 1 or part_ref is ref:
                continue
            for row, number in _against(part_ref, files, signature_of):
                row.look_alike_similarity = number
    progress(done, total)
    return measured


def _against(
    ref: ManifestRow | None,
    rows: list[ManifestRow],
    signature_of: Callable[[str], Signature | None],
) -> Iterator[tuple[ManifestRow, int]]:
    """Each of ``rows`` that can be measured against ``ref``, with its number."""
    ref_signature = signature_of(ref.source_path) if ref is not None else None
    if ref_signature is None:
        return
    for row in rows:
        if row is ref or row.source_hash == ref.source_hash:
            yield row, percent(1.0, identical=True)
        elif (signature := signature_of(row.source_path)) is not None:
            yield row, percent(similarity(ref_signature, signature), identical=False)
