"""The clips that a Set Action frees when it keeps or skips their photos (R-REVIEW-7).

The window says which clips go along with a press (``frontend/src/lib/clipsInList.ts``),
but only the server knows which files a pattern finds. This is the freeing half of that
rule: a photo that is kept or skipped stays on the disk, so its clip must not stay
marked for delete. Set Action never marks a clip that its pattern did not find.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable

from core.models import PhotoGroup, PhotoRecord
from scanner.media import is_video


def clips_to_free(groups: Iterable[PhotoGroup], kept: Collection[str]) -> list[str]:
    """The clips that lose their delete mark when the files ``kept`` are not deleted.

    A clip belongs to the photos with its ContentIdentifier in its group and folder. A
    clip that is in ``kept`` itself is not named again.
    """
    found: dict[str, None] = {}
    for group in groups:
        captures: dict[str, list[PhotoRecord]] = defaultdict(list)
        for record in group.items:
            if record.content_identifier:
                captures[record.content_identifier].append(record)
        for capture in captures.values():
            found.update(dict.fromkeys(_freed(capture, kept)))
    return list(found)


def _freed(capture: list[PhotoRecord], kept: Collection[str]) -> list[str]:
    def is_marked(record: PhotoRecord) -> bool:
        return record.user_decision == "delete" and record.file_path not in kept

    photos = [record for record in capture if not is_video(record.file_path)]
    kept_in = {photo.folder_path for photo in photos if photo.file_path in kept}
    if not kept_in:
        return []
    videos = [record for record in capture if is_video(record.file_path)]
    own = [video.file_path for video in videos if is_marked(video) and video.folder_path in kept_in]
    if own or not all(is_marked(video) for video in videos):
        return own
    # A copy in another folder is kept, and every clip would go: one of those that went
    # with their own photos stays for it.
    photos_of = defaultdict(list)
    for photo in photos:
        photos_of[photo.folder_path].append(photo)
    left_over = [
        video
        for video in videos
        if photos_of[video.folder_path] and all(map(is_marked, photos_of[video.folder_path]))
    ]
    return [
        video.file_path
        for video in sorted(left_over, key=lambda video: (video.is_locked, video.file_path))[:1]
    ]
