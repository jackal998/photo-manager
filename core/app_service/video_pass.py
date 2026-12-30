"""Finds the videos of a scan that show one recording (``scanner.video_look``)."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import TYPE_CHECKING, NamedTuple, Protocol

from loguru import logger

from scanner.media import is_video
from scanner.thumb_store import ThumbStore
from scanner.video_look import StoredLook, VideoLook, same_recordings

if TYPE_CHECKING:
    from pathlib import Path

    from scanner.dedup import HashResult

# Each holds one ffmpeg with two threads.
READERS = max(1, min(4, (os.cpu_count() or 2) // 2))


class SameVideos(NamedTuple):
    """The pairs of paths that show one recording, and how many videos are not compared
    because they could not be read."""

    pairs: list[tuple[str, str]]
    unread: int


class Reader(Protocol):
    def read(self, path: Path) -> VideoLook | None: ...


class LookCache(Protocol):
    def get(self, sha256: str) -> bytes | None: ...
    def put(self, sha256: str, data: bytes) -> None: ...


def videos_to_compare(results: list[HashResult]) -> list[HashResult]:
    """One of every group of equal files, because its copies follow it. A clip of a Live
    Photo is left out: it belongs to its photo, by the identifier both carry, and must not
    pull the groups of two photos together. So is an equal file whose identifier could not
    be read, and a video with the name of a picture, which the review does not call a video."""
    clips = {result.sha256 for result in results if result.content_identifier is not None}
    by_content: dict[str, HashResult] = {}
    for result in sorted(results, key=lambda r: str(r.record.path)):
        is_plain_video = result.record.file_type in ("mp4", "mov") and is_video(str(result.record.path))
        if is_plain_video and result.sha256 not in clips:
            by_content.setdefault(result.sha256, result)
    return list(by_content.values()) if len(by_content) > 1 else []


def find_same_videos(
    videos: list[HashResult],
    reader: Reader,
    cache: LookCache | None,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> SameVideos:
    """Compares ``videos``. What goes wrong here costs a pair, never the scan."""
    looks: dict[int, StoredLook] = {}
    with ThumbStore() as store:

        def take(at: int) -> StoredLook | None:
            try:
                return None if cancelled() else look_of(at)
            except Exception as error:  # noqa: BLE001 - one odd file, or a full disk
                logger.warning("a video is not compared: {!r}", error)
                return None

        def look_of(at: int) -> StoredLook | None:
            video = videos[at]
            kept = cache.get(video.sha256) if cache is not None else None
            if kept is not None:
                try:
                    return StoredLook(VideoLook.from_bytes(kept).length, store.put(kept))
                except ValueError:
                    logger.warning("a kept video look is damaged; the video is read again")
            look = reader.read(video.record.path)
            if look is None:
                return None
            data = look.to_bytes()
            if cache is not None:
                cache.put(video.sha256, data)
            return StoredLook(look.length, store.put(data))

        with ThreadPoolExecutor(READERS, thread_name_prefix="video-look") as pool:
            jobs = {pool.submit(take, at): at for at in range(len(videos))}
            for done, job in enumerate(as_completed(jobs), 1):
                look = job.result()
                if look is not None:
                    looks[jobs[job]] = look
                progress(done, len(videos))
        known = sorted(looks)
        try:
            pairs = same_recordings([looks[at] for at in known], cancelled)
        except OSError as error:
            logger.warning("the videos are not compared: {!r}", error)
            return SameVideos([], len(videos))
        names = [str(videos[at].record.path) for at in known]
        return SameVideos([(names[a], names[b]) for a, b in pairs], len(videos) - len(looks))
