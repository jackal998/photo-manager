"""The clips of Live Photos on the server: a clip is deleted only with its photo (R-REVIEW-7).

The window says which clips go along with a press (``frontend/src/lib/clipsInList.ts``).
Two parts of the rule can only be decided here:

- Set Action: only the server knows which files a pattern finds. A photo that is kept or
  skipped stays on the disk, so its clip must not stay marked for delete. Set Action
  never marks a clip that its pattern did not find.
- Execute: only the server sees which photos stay in the end. ``ClipsOfExecute`` has the
  whole rule for that moment.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from contextlib import closing
from dataclasses import dataclass, field

from core.models import PhotoGroup, PhotoRecord
from infrastructure.list_file import connect
from scanner.media import is_video

# Why Execute leaves a clip, in its ``failed`` list. The window has the words for them
# (web.execute_dialog.reason.*).
CLIP_PHOTO_NOT_DELETED = "clip_photo_not_deleted"

_CAPTURES_SQL = """
SELECT source_path, group_id, content_identifier, outcome FROM migration_manifest
 WHERE content_identifier != '' AND group_id != ''
"""


def clips_to_free(groups: Iterable[PhotoGroup], kept: Collection[str]) -> list[str]:
    """The clips that lose their delete mark when the files ``kept`` are not deleted.

    A clip belongs to the photos with its ContentIdentifier in its group and folder. A
    clip that is in ``kept`` itself is not named again.
    """
    return list(dict.fromkeys(p for capture in _captures_in(groups) for p in _freed(capture, kept)))


def clips_left_with_photos(
    groups: Iterable[PhotoGroup], chosen: Collection[str], locked: Collection[str]
) -> set[str]:
    """The clips among ``chosen`` that a delete mark leaves although the pattern found them.

    Only a clip that is chosen without its photo is chosen by itself. One that is chosen
    together with a photo beside it is left when that photo is left for its lock
    (``locked``), and gets no mark that its photos would not give it: while one beside it
    stays, or when it is the last clip and a copy of the photo stays. Keep and Skip leave
    no clip: they only ever delete less.
    """
    if not any(map(is_video, chosen)):
        return set()
    return {
        path for capture in _captures_in(groups) for path in _left_with(capture, chosen, locked)
    }


def _captures_in(groups: Iterable[PhotoGroup]) -> Iterable[list[PhotoRecord]]:
    """The files of each Live Photo in each group."""
    for group in groups:
        captures: dict[str, list[PhotoRecord]] = defaultdict(list)
        for record in group.items:
            if record.content_identifier:
                captures[record.content_identifier].append(record)
        yield from captures.values()


def _left_with(
    capture: list[PhotoRecord], chosen: Collection[str], locked: Collection[str]
) -> list[str]:
    photos = [record for record in capture if not is_video(record.file_path)]
    videos = [record for record in capture if is_video(record.file_path)]

    def is_left(record: PhotoRecord) -> bool:
        return record.file_path in locked

    def goes(record: PhotoRecord) -> bool:
        is_chosen = record.file_path in chosen and not is_left(record)
        return is_chosen or record.user_decision == "delete"

    left, followers = [], []
    for video in videos:
        beside = [photo for photo in photos if photo.folder_path == video.folder_path]
        chosen_beside = [photo for photo in beside if photo.file_path in chosen]
        if video.file_path not in chosen or not chosen_beside:
            continue
        stays = video.photo_skipped or not all(map(goes, beside))
        (left if stays or any(map(is_left, chosen_beside)) else followers).append(video)
    if followers and not all(map(goes, photos)):
        # One that is left does not stay when it is marked already.
        others = [video for video in videos if video not in followers]
        if all(video.user_decision == "delete" or (goes(video) and video not in left) for video in others):
            left.append(min(followers, key=lambda v: (v.user_decision == "delete", v.file_path)))
    return [video.file_path for video in left]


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
    # with their own photos stays for it, or whose photos were deleted before.
    photos_of = defaultdict(list)
    for photo in photos:
        photos_of[photo.folder_path].append(photo)
    left_over = [
        video
        for video in videos
        if all(map(is_marked, photos_of[video.folder_path]))
    ]
    return [
        video.file_path
        for video in sorted(left_over, key=lambda video: (video.is_locked, video.file_path))[:1]
    ]


@dataclass
class _Capture:
    """The files of one Live Photo in one group, as the saved list has them."""

    # Not to be looked at: nobody knows whether these are there, so the clip stays.
    is_foreign: Callable[[str], bool]
    # The photos that this Execute is to delete, by folder: a clip belongs to those beside it.
    photos: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    # Where an Execute before this one has deleted a photo.
    deleted_in: set[str] = field(default_factory=set)
    # The photos that this Execute does not touch: kept, skipped, or not chosen for it.
    kept: list[str] = field(default_factory=list)
    # The clips that this Execute is to delete, and all others that were not deleted.
    clips: list[str] = field(default_factory=list)
    other_clips: list[str] = field(default_factory=list)

    def add(self, path: str, outcome: str, is_planned: bool) -> None:
        if is_video(path):
            if is_planned:
                self.clips.append(path)
            elif outcome != "deleted":
                self.other_clips.append(path)
        elif is_planned:
            self.photos[_folder_of(path)].append(path)
        elif outcome == "deleted":
            self.deleted_in.add(_folder_of(path))
        else:
            self.kept.append(path)

    def is_photo_left_beside(self, clip: str, left: Collection[str], missing: Collection[str]) -> bool:
        """A photo beside ``clip`` was to go and stays. A missing one is looked up once
        more: a network drive that was away for a moment has it all."""
        beside = self.photos.get(_folder_of(clip), ())
        return any(photo in left or (photo in missing and os.path.exists(photo)) for photo in beside)

    def reason_to_stay(
        self,
        clip: str,
        left: Collection[str],
        missing: Collection[str],
    ) -> str | None:
        if self.is_photo_left_beside(clip, left, missing):
            return CLIP_PHOTO_NOT_DELETED
        folder = _folder_of(clip)
        beside = self.photos.get(folder, ())
        goes_with_a_photo = bool(beside) or folder in self.deleted_in
        if not goes_with_a_photo or any(_folder_of(photo) == folder for photo in self.kept):
            return None
        staying = [p for photos in self.photos.values() for p in photos if p in left or p in missing]
        staying += self.kept
        # In this order: next to a kept copy lies its own clip as a rule, and that is all
        # that has to be looked up then.
        if not staying or self._stays_another(clip, left, missing) or all(map(self._is_gone, staying)):
            return None
        return CLIP_PHOTO_NOT_DELETED

    def _stays_another(self, clip: str, left: Collection[str], missing: Collection[str]) -> bool:
        others = [
            other for other in self.clips
            if other != clip
            and (other in left or self.is_photo_left_beside(other, left, missing))
        ]
        return any(not self.is_foreign(one) and os.path.exists(one) for one in [*self.other_clips, *others])

    def _is_gone(self, path: str) -> bool:
        return not self.is_foreign(path) and is_gone(path)


class ClipsOfExecute:
    """Which clips of one Execute wait for their photos, and which stay with them.

    One rule, from the saved list alone. A clip goes with a photo when a photo beside it,
    in its folder, is deleted by this Execute or was deleted by an earlier one. It stays

    - while a photo beside it that was to go could not be deleted, and
    - when it is the last clip of the Live Photo and any photo of it in the group stays,
      in whatever folder and for whatever reason: not deleted, away with its folder,
      skipped before, or kept.

    A clip without such a photo, or next to one that stays by the user's choice, was
    chosen by itself. It is deleted like any other file.
    """

    def __init__(
        self,
        manifest_path: str,
        planned: Collection[str],
        is_foreign: Callable[[str], bool] = lambda path: False,
    ) -> None:
        """``planned``: all files this Execute is to delete, with those it refuses.
        ``is_foreign``: a file that must not be looked at, see path_safety.is_foreign_share."""
        # One file can be in two groups. Then it is a clip in each of them.
        self._captures_of: dict[str, list[_Capture]] = defaultdict(list)
        self._beside: dict[str, list[str]] = {}
        # A list without clips is not read once more.
        if not any(map(is_video, planned)):
            return
        with closing(connect(manifest_path)) as conn:
            rows = conn.execute(_CAPTURES_SQL).fetchall()
        planned = set(planned)
        captures = {
            (group_id, capture_id): _Capture(is_foreign)
            for path, group_id, capture_id, _ in rows
            if path in planned and is_video(path)
        }
        for path, group_id, capture_id, outcome in rows:
            capture = captures.get((group_id, capture_id))
            if capture is not None:
                capture.add(path, outcome, path in planned)
        for capture in captures.values():
            for clip in capture.clips:
                self._captures_of[clip].append(capture)
        live_photos: dict[tuple[str, str], dict[str, None]] = defaultdict(dict)
        for path, _, capture_id, _ in rows:
            if path in planned:
                live_photos[capture_id, _folder_of(path)][path] = None
        for files in live_photos.values():
            if any(map(is_video, files)):
                self._beside.update(dict.fromkeys(files, list(files)))

    def together(self, path: str) -> list[str]:
        """The files that go or stay as one: ``path``, and the planned files of the same Live
        Photo in its folder. Two photos (a HEIC and a JPG) can share a clip."""
        return self._beside.get(path, [path])

    def after_their_photos(self, paths: list[str]) -> list[str]:
        """``paths`` with each clip straight after the last photo of its Live Photo.

        Not at the end of all: when the app stops between the two, one clip is left
        without its photo, and not every one.
        """
        if not self._captures_of:
            return paths
        rank = {path: i for i, path in enumerate(paths)}

        def turn(path: str) -> tuple[int, bool]:
            captures = self._captures_of.get(path, ())
            photos = (p for capture in captures for beside in capture.photos.values() for p in beside)
            return max(rank[path], *(rank.get(photo, 0) for photo in photos), 0), bool(captures)

        return sorted(paths, key=turn)

    def reason_to_stay(
        self,
        clip: str,
        left: Collection[str],
        missing: Collection[str],
    ) -> str | None:
        """Why ``clip`` is not deleted now, or None when it may go.

        Args:
            clip: The file whose turn it is.
            left: The files of this Execute that were not deleted.
            missing: Those that were not on the disk.
        """
        reasons = (
            capture.reason_to_stay(clip, left, missing)
            for capture in self._captures_of.get(clip, ())
        )
        return next(filter(None, reasons), None)


def _folder_of(path: str) -> str:
    return os.path.normcase(os.path.dirname(path))


def is_gone(path: str) -> bool:
    """It is not there, and that is sure: when its folder is not there either, a drive or
    a network folder can be away."""
    return not os.path.exists(path) and os.path.isdir(os.path.dirname(path))
