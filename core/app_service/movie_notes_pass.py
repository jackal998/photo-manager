"""Reads the notes of the videos that may be copies of one another, before they are called so.

Two files with the same sound and picture are copies (``scanner.dedup``), and one of them may be
marked. What the scan knows of their notes is only what it can read, so here everything else in
them is added to the facts (:mod:`scanner.movie_notes`). Only the videos that play the same as
another one are opened, once: the answer is kept for the next scan by the content of the file.
"""
from __future__ import annotations

import struct
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from loguru import logger

from scanner.dedup import HashResult, plain_videos
from scanner.facts import Fact, Fingerprint
from scanner.movie_notes import notes_of

_READERS = 8  # they wait for the drive


def add_all_notes(
    results: list[HashResult],
    cancelled: Callable[[], bool] = lambda: False,
    known: dict[str, frozenset[Fact]] | None = None,
) -> int:
    """Complete the facts of each video that plays the same as another file. A video whose notes
    cannot be read loses its fingerprint for this scan, so nothing calls it a copy.

    ``known`` holds answers of earlier scans by SHA-256. Afterwards it holds those that this
    scan asked for, and no others. Returns how many files were read."""
    earlier = dict(known or {})
    if known is not None:
        known.clear()
    movies: dict[bytes, dict[str, list[HashResult]]] = defaultdict(lambda: defaultdict(list))
    for video in plain_videos(results):
        if video.picture_digest is not None:
            movies[video.picture_digest.content][video.sha256].append(video)
    asked = [files for movie in movies.values() if len(movie) > 1 for files in movie.values()]

    def read(files: list[HashResult]) -> frozenset[Fact] | None:
        if files[0].sha256 in earlier:
            return earlier[files[0].sha256]
        return None if cancelled() else _notes_of_any(files)

    with ThreadPoolExecutor(_READERS) as pool:
        for files, notes in zip(asked, pool.map(read, asked), strict=True):
            if notes is not None and known is not None:
                known[files[0].sha256] = notes
            for video in files:
                video.picture_digest = None if notes is None else Fingerprint(
                    video.picture_digest.content, video.picture_digest.facts | notes
                )
    return sum(files[0].sha256 not in earlier for files in asked)


def _notes_of_any(files: list[HashResult]) -> frozenset[Fact] | None:
    """They are equal, so one answers for all."""
    for video in files:
        path, record = video.record.path, video.record
        try:
            notes = notes_of(path)
            seen = path.stat()
        except (OSError, ValueError, IndexError, RuntimeError, SyntaxError, struct.error) as error:
            logger.warning("The notes of a video cannot be read, so it is no copy of another one: {}: {}", path, error)
            continue
        if (seen.st_size, seen.st_mtime_ns) == (record.size, record.mtime_ns):
            return notes
    return None
