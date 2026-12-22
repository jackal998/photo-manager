"""Hand the scan's thumbnails to the review screen's picture cache.

The hash pass already made every review thumbnail (``scanner.thumbnail``) and
the similarity pass has read it. Without this step the review would open and
decode each of those files a second time. Only grouped rows are handed over:
they are the ones the review is about, and each picture takes disk space.
"""
from __future__ import annotations

import io
from collections.abc import Callable, Iterable
from pathlib import Path

from PIL import Image

from scanner.dedup import HashResult, ManifestRow
from scanner.thumbnail import DRAFT_UNDERSHOOT, THUMBNAIL_SIDE

#: ``(resolved path, source mtime in ns, JPEG bytes) -> stored?``
KeepThumbnail = Callable[[str, int, bytes], bool]


def _large_enough(jpeg: bytes, hashed: HashResult) -> bool:
    """Whether the thumbnail is as large as the review would make it.

    A RAW file can carry a small embedded preview. The scan measures from it,
    but the review decodes such a file in full, so keeping the small picture
    would blur the row.
    """
    wanted = THUMBNAIL_SIDE * (1.0 - DRAFT_UNDERSHOOT)
    source = max(hashed.pixel_width or 0, hashed.pixel_height or 0)
    with Image.open(io.BytesIO(jpeg)) as thumbnail:
        return max(thumbnail.size) >= (min(source, wanted) if source else wanted)


def hand_over_thumbnails(
    rows: Iterable[ManifestRow],
    hash_results: Iterable[HashResult],
    keep: KeepThumbnail,
    cancelled: Callable[[], bool] = lambda: False,
) -> tuple[int, int]:
    """Give ``keep`` the thumbnail of every grouped row; return how many it
    stored and how many could not be stored.

    The path is resolved first, because the image route keys its cache on the
    resolved path: a mapped drive becomes its network form there, and an
    unresolved key would never be found. The folder is resolved once for all
    its files (a network round trip each); the walk skips links and returns
    names as they are on disk, so the last part needs no resolving.
    """
    grouped = {row.source_path for row in rows if row.group_id}
    folders: dict[Path, Path] = {}
    stored = failed = 0
    for hashed in hash_results:
        if cancelled():
            break
        record = hashed.record
        if hashed.thumb is None or record.mtime_ns is None or str(record.path) not in grouped:
            continue
        try:
            jpeg = hashed.thumb.bytes()
            if not _large_enough(jpeg, hashed):
                continue
            parent = record.path.parent
            if parent not in folders:
                folders[parent] = parent.resolve()
            stored += keep(str(folders[parent] / record.path.name), record.mtime_ns, jpeg)
        except (OSError, ValueError, IndexError, RuntimeError):
            failed += 1
    return stored, failed
