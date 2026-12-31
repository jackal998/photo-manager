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
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from functools import cached_property

from PIL import Image

from core.app_service.known_files import PictureLater
from core.app_service.review_view import pick_ref_winner
from scanner.dedup import HashResult, ManifestRow
from scanner.look_alikes import look_alike_groups_of_scan
from scanner.similarity import Signature, percent, similarity


# Each can hold a RAW of 100 MB.
_READERS = 4

# The bytes of the Ref and of the other picture, each as its SHA-256.
Pair = tuple[str, str]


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


@dataclass(frozen=True)
class _Ref:
    """What the numbers of a group are against. Without a picture there are none."""

    row: ManifestRow
    hashed: HashResult | None

    @cached_property
    def signature(self) -> Signature | None:
        return _signature(self.hashed)

    @property
    def has_picture(self) -> bool:
        """An earlier scan saw the picture of a photo that this one has not read."""
        if self.hashed is not None and isinstance(self.hashed.thumb, PictureLater):
            return True
        return self.signature is not None


def apply_similarity_to_rows(
    rows: Iterable[ManifestRow],
    hash_results: Iterable[HashResult],
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int], None] = lambda done, total: None,
    known: dict[Pair, int] | None = None,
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
    ``known`` holds numbers of earlier scans. Afterwards it holds those that this scan asked
    for, and no others.
    """
    earlier, asked = known or {}, {}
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
    if known is not None:
        _read_pictures_wanted(groups.values(), hashed_by_path, earlier, cancelled)
    for members in groups.values():
        if cancelled():
            break
        progress(done, total)
        done += len(members)
        for row, (ref, part_ref) in _with_refs(members, hashed_by_path):
            numbers = _numbers(row, (ref, part_ref), hashed_by_path, earlier, asked)
            if numbers[0] is not None:
                row.similarity = numbers[0]
                measured += ref is not None and row is not ref.row
            if numbers[1] is not None:
                row.look_alike_similarity = numbers[1]
    progress(done, total)
    if known is not None:
        known.clear()
        known.update(asked)
    return measured


def _with_refs(
    members: list[tuple[ManifestRow, str]], hashed_by_path: dict[str, HashResult]
) -> Iterator[tuple[ManifestRow, tuple[_Ref | None, _Ref | None]]]:
    """Each row of a group with the Ref of the group and that of its look-alike group."""
    parts: dict[str, list[ManifestRow]] = defaultdict(list)
    for row, part in members:
        parts[part].append(row)
    ref = _ref_of([row for row, _ in members], hashed_by_path)
    for files in parts.values():
        part_ref = None
        if len(files) > 1 and (ref is None or not any(row is ref.row for row in files)):
            part_ref = _ref_of(files, hashed_by_path)
        for row in files:
            yield row, (ref, part_ref)


def _read_pictures_wanted(
    groups: Iterable[list[tuple[ManifestRow, str]]],
    hashed_by_path: dict[str, HashResult],
    earlier: dict[Pair, int],
    cancelled: Callable[[], bool],
) -> None:
    """Of photos that this scan has not read, those whose number is not known. That is a
    handful, or nearly all when the numbers are gone: too many to read one after the other."""
    wanted: dict[int, PictureLater] = {}
    for members in groups:
        for row, refs in _with_refs(members, hashed_by_path):
            own = hashed_by_path.get(row.source_path)
            if own is None or own.thumb is None:
                continue  # a video, and there is one in the group of every Live Photo
            for ref in refs:
                if ref is None or row.source_hash == ref.row.source_hash:
                    continue
                if (ref.row.source_hash, row.source_hash) in earlier:
                    continue
                for hashed in (ref.hashed, own):
                    if hashed is not None and isinstance(hashed.thumb, PictureLater):
                        wanted[id(hashed.thumb)] = hashed.thumb

    def read(picture: PictureLater) -> None:
        with suppress(OSError, ValueError, RuntimeError):  # it gets no number, as below
            if not cancelled():
                picture.bytes()

    if wanted:
        with ThreadPoolExecutor(_READERS) as pool:
            list(pool.map(read, wanted.values()))


def _ref_of(rows: list[ManifestRow], hashed_by_path: dict[str, HashResult]) -> _Ref | None:
    row = pick_ref_winner(rows)
    return None if row is None else _Ref(row, hashed_by_path.get(row.source_path))


def _numbers(
    row: ManifestRow,
    refs: tuple[_Ref | None, ...],
    hashed_by_path: dict[str, HashResult],
    earlier: dict[Pair, int],
    asked: dict[Pair, int],
) -> list[int | None]:
    """The number of ``row`` against each of ``refs``, or None where there is none.

    A signature takes about 2 MB, so only those of the Refs are kept: a burst can have
    hundreds of files. The thumbnail of ``row`` is read once, and only when it is needed.
    """
    numbers: list[int | None] = []
    own: Signature | None = None
    is_read = False
    for ref in refs:
        if ref is None or not ref.has_picture:
            numbers.append(None)
            continue
        if row is ref.row or row.source_hash == ref.row.source_hash:
            numbers.append(percent(1.0, identical=True))
            continue
        hashed = hashed_by_path.get(row.source_path)
        if hashed is None or hashed.thumb is None:  # the same bytes can lie elsewhere as a photo
            numbers.append(None)
            continue
        pair = (ref.row.source_hash, row.source_hash)
        number = asked.get(pair, earlier.get(pair))
        if number is None:
            if not is_read:
                kept = next((other for other in refs if other is not None and other.row is row), None)
                own = _signature(hashed) if kept is None else kept.signature
                is_read = True
            if own is not None and ref.signature is not None:
                number = percent(similarity(ref.signature, own), identical=False)
        if number is not None:
            asked[pair] = number
        numbers.append(number)
    return numbers
