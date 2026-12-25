"""The clips of Live Photos on the server: a clip is deleted only with its photo (R-REVIEW-7).

The window says which clips go along with a press (``frontend/src/lib/clipsInList.ts``).
Two parts of the rule can only be decided here:

- Set Action: only the server knows which files a pattern finds. A photo that is kept or
  skipped stays on the disk, so its clip must not stay marked for delete. Set Action
  never marks a clip that its pattern did not find.
- Execute: only the server sees that a photo could not be deleted. Its clip stays then.
"""

from __future__ import annotations

import os
import sqlite3
from collections import defaultdict
from collections.abc import Collection, Iterable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from core.models import PhotoGroup, PhotoRecord
from scanner.media import is_video

# Why Execute leaves a clip, in its ``failed`` list. The window has the words for them
# (web.execute_dialog.reason.*).
CLIP_PHOTO_NOT_DELETED = "clip_photo_not_deleted"
CLIP_PHOTO_NOT_RECORDED = "clip_photo_not_recorded"

_CAPTURES_SQL = """
SELECT source_path, group_id, content_identifier FROM migration_manifest
 WHERE content_identifier IS NOT NULL AND content_identifier != ''
   AND outcome IN ('', 'ignored')
"""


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


@dataclass
class _Capture:
    """The files of one Live Photo in one group, as far as this Execute deletes them."""

    # By folder: a clip belongs to the photos beside it.
    photos: dict[Path, set[str]] = field(default_factory=lambda: defaultdict(set))
    clips: set[str] = field(default_factory=set)
    # Another clip of it is not to be deleted.
    has_clip_that_stays: bool = False

    def photos_beside(self, clip: str) -> set[str]:
        return self.photos.get(Path(clip).parent, set())


class ClipsOfExecute:
    """Which clips of one Execute wait for their photos, and which stay with them.

    Only a clip that goes together with a photo beside it is in here. One that the user
    has chosen without its photo is deleted like any other file.
    """

    def __init__(self, manifest_path: str, planned: Collection[str]) -> None:
        """``planned``: all files this Execute is to delete, with those it refuses."""
        self._capture_of: dict[str, _Capture] = {}
        # A list without clips is not read once more.
        if not any(map(is_video, planned)):
            return
        with closing(sqlite3.connect(manifest_path)) as conn:
            rows = conn.execute(_CAPTURES_SQL).fetchall()
        planned = set(planned)
        captures: dict[tuple[str, str], _Capture] = defaultdict(_Capture)
        for path, group_id, content_identifier in rows:
            capture = captures[group_id, content_identifier]
            if not is_video(path):
                if path in planned:
                    capture.photos[Path(path).parent].add(path)
            elif path in planned:
                capture.clips.add(path)
            else:
                capture.has_clip_that_stays = True
        self._capture_of = {
            clip: capture
            for capture in captures.values()
            for clip in capture.clips
            if capture.photos_beside(clip)
        }

    def after_their_photos(self, paths: list[str]) -> list[str]:
        """``paths`` with each clip straight after the last photo of its Live Photo.

        Not at the end of all: when the app stops between the two, one clip is left
        without its photo, and not every one.
        """
        if not self._capture_of:
            return paths
        rank = {path: i for i, path in enumerate(paths)}

        def turn(path: str) -> tuple[int, bool]:
            capture = self._capture_of.get(path)
            if capture is None:
                return rank[path], False
            photos = (rank.get(photo, 0) for beside in capture.photos.values() for photo in beside)
            return max(rank[path], *photos), True

        return sorted(paths, key=turn)

    def reason_to_stay(
        self,
        clip: str,
        left: Collection[str],
        missing: Collection[str],
        unrecorded: Collection[str],
    ) -> str | None:
        """Why ``clip`` is not deleted now, or None when it may go with its photo.

        Args:
            clip: The file whose turn it is.
            left: The files of this Execute that were not deleted.
            missing: Those that were not on the disk. The clip of such a photo goes, or
                no Execute would ever take it. Only these are looked up once more: a
                network drive that was away for a moment has them all.
            unrecorded: The files that are deleted, but not in the list file.
        """
        capture = self._capture_of.get(clip)
        if capture is None:
            return None
        beside = capture.photos_beside(clip)
        if _any_in(beside, left) or any(p in missing and os.path.exists(p) for p in beside):
            return CLIP_PHOTO_NOT_DELETED
        if _any_in(beside, unrecorded):
            return CLIP_PHOTO_NOT_RECORDED
        # A copy of the photo in another folder stays: the last clip stays for it.
        is_copy_left = any(_any_in(photos, left) for photos in capture.photos.values())
        if is_copy_left and not self._stays_another(capture, clip, left):
            return CLIP_PHOTO_NOT_DELETED
        return None

    @staticmethod
    def _stays_another(capture: _Capture, clip: str, left: Collection[str]) -> bool:
        return capture.has_clip_that_stays or any(
            other in left or _any_in(capture.photos_beside(other), left)
            for other in capture.clips
            if other != clip
        )


def _any_in(paths: Iterable[str], where: Collection[str]) -> bool:
    return any(path in where for path in paths)
