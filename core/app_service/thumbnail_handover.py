"""Hand the scan's thumbnails to the review screen's picture cache.

The hash pass already made every review thumbnail (``scanner.thumbnail``) and
the similarity pass has read it. Without this step the review would open and
decode each of those files a second time. Only grouped rows are handed over:
they are the ones the review is about, and each picture takes disk space.
"""
from __future__ import annotations

import io
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from PIL import Image

from core.app_service.known_files import PictureLater
from scanner.dedup import HashResult, ManifestRow
from scanner.thumbnail import DRAFT_UNDERSHOOT, SCAN_ONLY, THUMBNAIL_SIDE

#: ``(resolved path, source mtime in ns, what gives the JPEG bytes or None) -> stored?``
KeepThumbnail = Callable[[str, int, Callable[[], bytes | None]], bool]
# Each folder is a question to the drive, and a network drive answers many in one go.
_AT_ONCE = 50


def picture_of_scan(hashed: HashResult) -> bytes | None:
    """None: the review makes it itself. So it does for a photo that this scan did not read
    and whose picture was removed after weeks without use: to read thousands of photos here
    would cost what the scan has just saved."""
    if isinstance(hashed.thumb, PictureLater) and not hashed.thumb.is_here:
        return None
    jpeg = hashed.thumb.bytes()
    return jpeg if _as_the_review_makes_it(jpeg, hashed) else None


def _as_the_review_makes_it(jpeg: bytes, hashed: HashResult) -> bool:
    """Whether the review would make this very picture from the file.

    Two kinds of RAW differ. One with a small embedded preview: the scan
    measures from the preview, the review develops the file in full, so the
    small picture would blur the row. One without an embedded JPEG: the scan
    develops it with other settings (:data:`~scanner.thumbnail.SCAN_ONLY`).
    """
    wanted = THUMBNAIL_SIDE * (1.0 - DRAFT_UNDERSHOOT)
    source = max(hashed.pixel_width or 0, hashed.pixel_height or 0)
    with Image.open(io.BytesIO(jpeg)) as thumbnail:
        if thumbnail.info.get("comment") == SCAN_ONLY:
            return False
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
    its files (a network round trip each), many at a time; the walk skips links and returns
    names as they are on disk, so the last part needs no resolving.
    """
    grouped = {row.source_path for row in rows if row.group_id}
    wanted = [
        hashed for hashed in hash_results
        if hashed.thumb is not None and hashed.record.mtime_ns is not None and str(hashed.record.path) in grouped
    ]
    # Keyed on text: two Windows paths that differ only in case compare equal,
    # but a NAS can hold both folders (#170).
    folders = {str(hashed.record.path.parent): hashed.record.path.parent for hashed in wanted}

    def resolved(folder: Path) -> Path | None:
        if cancelled():
            return None
        try:
            return folder.resolve()
        except (OSError, ValueError, RuntimeError):
            return None

    with ThreadPoolExecutor(_AT_ONCE) as pool:
        folders = dict(zip(folders, pool.map(resolved, folders.values()), strict=True))
    stored = failed = 0
    for hashed in wanted:
        if cancelled():
            break
        record = hashed.record
        folder = folders[str(record.path.parent)]
        if folder is None:
            failed += 1
            continue
        try:
            stored += keep(str(folder / record.path.name), record.mtime_ns, partial(picture_of_scan, hashed))
        except (OSError, ValueError, IndexError, RuntimeError):
            failed += 1
    return stored, failed
