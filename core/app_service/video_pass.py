"""Finds the videos of a scan that show one recording (``scanner.video_look``)."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import TYPE_CHECKING, Protocol

from loguru import logger

from scanner.thumb_store import ThumbStore
from scanner.video_look import StoredLook, VideoLook, same_recordings

if TYPE_CHECKING:
    from pathlib import Path

    from scanner.dedup import HashResult

# Each holds one ffmpeg with two threads.
READERS = max(1, min(4, (os.cpu_count() or 2) // 2))

# Pairs of paths.
SameVideos = list[tuple[str, str]]


class Reader(Protocol):
    def read(self, path: Path) -> VideoLook | None: ...


class LookCache(Protocol):
    def get(self, sha256: str) -> bytes | None: ...
    def put(self, sha256: str, data: bytes) -> None: ...


def videos_to_compare(results: list[HashResult]) -> list[HashResult]:
    """One of every group of equal files, because its copies follow it. A clip of a Live
    Photo is left out: it belongs to its photo, by the identifier both carry, and must not
    pull the groups of two photos together."""
    by_content: dict[str, HashResult] = {}
    for result in sorted(results, key=lambda r: str(r.record.path)):
        if result.record.file_type in ("mp4", "mov") and result.content_identifier is None:
            by_content.setdefault(result.sha256, result)
    return list(by_content.values()) if len(by_content) > 1 else []


def find_same_videos(
    videos: list[HashResult],
    reader: Reader,
    cache: LookCache | None,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> tuple[SameVideos, int]:
    """The pairs of ``videos`` that show one recording, and how many could not be read."""
    looks: dict[int, StoredLook] = {}
    with ThumbStore() as store:

        def take(at: int) -> StoredLook | None:
            if cancelled():
                return None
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
        pairs = same_recordings([looks[at] for at in known], cancelled)
        names = [str(videos[at].record.path) for at in known]
        return [(names[a], names[b]) for a, b in pairs], len(videos) - len(looks)
