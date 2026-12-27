"""Settle the groups that ask about two shots of one scene (R-REVIEW-14).

A photo without a date, or two of one second, look alike, and the review asks whether one
is a copy. This step opens the photos of those groups and looks whether something moved
between them (:mod:`scanner.two_shots`). When it did, they are two shots: both stay and the
group asks nothing. It never marks a file, and it never answers for a file that the scan
calls a copy.

It reads the groups the way the review does, from a list file, so it opens only what the
review would ask about. A group with a copy that "Keep best" would mark keeps its question
whatever moved, so it is left out. One photo that cannot be told apart keeps the whole group open, so
the rest of that group is not compared. Every answer is kept for the next scan.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from threading import BoundedSemaphore
import time
from typing import NamedTuple, Protocol

from loguru import logger

from core.app_service.review_view import pairs_in_question
from core.models import PhotoRecord
from core.services.auto_select import _is_raw_path
from infrastructure.list_settings import GROUPING_WAYS
from infrastructure.manifest_repository import ManifestRepository
from infrastructure.two_shots_facts import Pair, pair_of
from scanner.media import is_video
from scanner.two_shots import Photo, are_two_shots

_WORKERS = 4
# While it is decoded, a photo takes several times the memory it takes after that.
_DECODING = BoundedSemaphore(2)
# A group of more is a burst; to compare each with each would take the time of many groups.
_PAIRS_MAX = 6
# A first scan of a large library would take longer. The next one goes on from there.
TIME_LIMIT_S = 10 * 60

_Question = list[tuple[PhotoRecord, PhotoRecord]]


class Memory(Protocol):
    """The answers of earlier scans (``infrastructure/two_shots_facts.py``)."""

    def read(self) -> dict[Pair, bool]: ...

    def keep(self, answers: dict[Pair, bool]) -> None: ...


class Found(NamedTuple):
    two_shots: set[Pair]
    groups: int  # that ask and can be compared
    settled: int
    left: int  # not compared, for want of time


def find_two_shots(
    questions: list[_Question],
    memory: Memory | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> Found:
    """The pairs of photos in these ``open_questions`` that are two shots.

    Once ``cancelled()`` or out of time, no more photos are opened. What was found until
    then is kept in ``memory``."""
    answers = memory.read() if memory and questions else {}
    asked: dict[Pair, bool] = {}
    until = time.monotonic() + TIME_LIMIT_S

    def settle(question: _Question) -> bool | None:
        """None: there was no time to compare it."""
        opened = lru_cache(maxsize=3)(_decoded)
        for one, other in question:
            pair = pair_of(one.source_hash, other.source_hash)
            if pair not in answers:
                if cancelled():
                    return False
                if time.monotonic() > until:
                    return None
                answer = _compared(opened, one, other)
                if answer is None:
                    return False
                answers[pair] = answer
            asked[pair] = answers[pair]
            if not answers[pair]:
                return False
        return True

    ends: list[bool | None] = []
    with ThreadPoolExecutor(_WORKERS) as pool:
        for end in pool.map(settle, questions):
            ends.append(end)
            progress(len(ends), len(questions))
    if memory and asked:
        memory.keep(asked)
    return Found({pair for pair, two in asked.items() if two}, len(questions), ends.count(True), ends.count(None))


def _decoded(path: str) -> Photo:
    with _DECODING:
        return Photo(Path(path))


def _compared(opened: Callable[[str], Photo], one: PhotoRecord, other: PhotoRecord) -> bool | None:
    """None when a file could not be read: the next scan tries again."""
    larger, smaller = sorted((one, other), key=_size, reverse=True)
    try:
        return are_two_shots(opened(larger.file_path), opened(smaller.file_path))
    except Exception as error:  # noqa: BLE001  (a damaged file raises almost anything)
        logger.info("Not compared: {}: {} and {}", type(error).__name__, larger.file_path, smaller.file_path)
        return None


def _size(record: PhotoRecord) -> tuple[int, bool, int, str]:
    area = (record.pixel_width or 0) * (record.pixel_height or 0)
    return area, record.shot_date is not None, record.file_size_bytes, record.source_hash or ""


def open_questions(list_path: Path) -> list[_Question]:
    """What each group of this list asks and a comparison may answer, in every way of
    grouping; a question that both ways ask comes once."""
    found: dict[frozenset[tuple[str, str]], _Question] = {}
    for way in GROUPING_WAYS:
        records = ManifestRepository().load(str(list_path), way)
        for number, group in groupby(records, key=lambda record: record.group_number):
            question = pairs_in_question(list(group)) if number > 0 else []
            per_file = Counter(one.file_path for one, _ in question)
            if not question or max(per_file.values()) > _PAIRS_MAX:
                continue
            if all(_can_be_compared(one) and _can_be_compared(other) for one, other in question):
                found.setdefault(frozenset((a.file_path, b.file_path) for a, b in question), question)
    return list(found.values())


def _can_be_compared(record: PhotoRecord) -> bool:
    path = record.file_path
    return bool(record.source_hash) and not _is_raw_path(path) and not is_video(path)
