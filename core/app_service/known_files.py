"""Take over what an earlier scan read of the files that have not changed since.

Reading is by far the longest part of a scan. A file counts as unchanged only when all of
its :class:`~scanner.file_stamp.FileStamp` is the same; when in doubt it is read. Taken over
is what the first half of a scan learns of one file. Everything that is decided from it, the
groups and the marks above all, is worked out anew in every scan.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
import json
from pathlib import Path
from typing import NamedTuple, Protocol

from loguru import logger

from infrastructure.read_files import ReadFile
from scanner.dedup import HashResult
from scanner.file_stamp import FileStamp, stamp_of
from scanner.grey_store import GreySigStore
from scanner.hasher import is_no_raw, run_hash_for_record
from scanner.media import type_by_name
from scanner.media_extract import MediaExtract
from scanner.read_recipe import CODEC
from scanner.thumb_store import Thumb, ThumbStore
from scanner.walker import FileRecord

_LOOKERS = 8
# Files that one of them looks at in one go, at most. One at a time, handing them out takes
# longer than looking on a quick disk; with few files, all of them have to have some.
_AT_ONCE = 50
# One write to the memory. What a scan read until it was stopped is there for the next one.
_SAVE_EVERY = 500
# Another program can hold the memory for a moment. Each try can take 5 s.
_TRIES = 3


class Memory(Protocol):
    """What earlier scans read (``infrastructure/read_files.py``)."""

    def find(self, wanted: Iterable[tuple[str, str]]) -> Iterable[ReadFile]: ...

    def keep(self, files: Iterable[ReadFile]) -> bool: ...

    def numbers(self, recipe: int, table: str = ...) -> dict[tuple[str, str], int]: ...

    def keep_numbers(self, numbers: Mapping[tuple[str, str], int], recipe: int, table: str = ...) -> None: ...

    def scenes(self, recipe: int) -> dict[bytes, float]: ...

    def keep_scenes(self, numbers: Mapping[bytes, float], recipe: int, most: int) -> None: ...

    def movie_notes(self, recipe: int) -> dict[str, frozenset]: ...

    def keep_movie_notes(self, notes: Mapping[str, Iterable[tuple[str, float | str]]], recipe: int) -> None: ...


class PictureLater:
    """The review thumbnail of a photo that this scan has not read. Hardly ever wanted, as
    the numbers made from it are known too; then the photo is read after all."""

    def __init__(self, record: FileRecord, sha256: str, thumbs: ThumbStore) -> None:
        self._record, self._sha256, self._thumbs = record, sha256, thumbs
        self._stored: Thumb | None = None
        self._is_lost = False

    @property
    def is_here(self) -> bool:
        return self._stored is not None

    def bytes(self) -> bytes:
        """Raises ``ValueError`` when the photo is not the known one any more."""
        if self._stored is None:
            read = None if self._is_lost else run_hash_for_record(0, self._record)[1]
            if not isinstance(read, HashResult) or read.sha256 != self._sha256 or read.thumb is None:
                self._is_lost = True
                raise ValueError("the photo has changed during the scan")
            self._stored = self._thumbs.put(read.thumb.bytes())
        return self._stored.bytes()


class Known(NamedTuple):
    results: dict[int, HashResult]  # by the place in the records
    extracts: dict[Path, MediaExtract]

    @property
    def not_sure(self) -> list[str]:
        """Files on a drive that does not tell of every change."""
        records = [result.record for result in self.results.values()]
        return [str(one.path) for one in records if one.stamp is None or not one.stamp.tells_every_change]


def recall(
    records: list[FileRecord],
    memory: Memory,
    greys: GreySigStore,
    thumbs: ThumbStore,
    cancelled: Callable[[], bool] = lambda: False,
) -> Known:
    """What is known of ``records``. All others have to be read.

    A server takes its time to answer about a file. What is known of the files before it is
    taken over meanwhile."""
    places: dict[str, list[int]] = {}  # two sources can overlap
    for at, record in enumerate(records):
        if _can_be_text(record.path):
            places.setdefault(str(record.path), []).append(at)
    known = Known({}, {})
    stamps: dict[str, FileStamp] = {}

    def wanted() -> Iterator[tuple[str, str]]:
        for path, stamp in _stamps(list(places), cancelled):
            if stamp is not None:
                stamps[path] = stamp
                yield path, _text(stamp)

    for found in memory.find(wanted()):
        if cancelled():
            break
        for at in places[found.path]:
            if records[at].is_type_sure and records[at].file_type != found.file_type:
                continue
            try:
                result, extract = _taken_over(found, records[at], stamps[found.path], greys, thumbs)
            except Exception as error:  # noqa: BLE001 - whatever was stored, a scan goes on
                logger.warning("Read again, as its facts cannot be used: {}", error)
                continue
            known.results[at] = result
            if extract is not None:
                known.extracts[result.record.path] = extract
    return known


def _stamps(paths: list[str], cancelled: Callable[[], bool]) -> Iterator[tuple[str, FileStamp | None]]:
    def look(path: str) -> tuple[str, FileStamp | None]:
        try:
            return path, None if cancelled() else stamp_of(Path(path))
        except (OSError, ValueError):
            return path, None

    size = max(1, min(_AT_ONCE, len(paths) // (4 * _LOOKERS)))
    parts = [paths[at:at + size] for at in range(0, len(paths), size)]
    with ThreadPoolExecutor(_LOOKERS) as pool:
        for seen in pool.map(lambda part: [look(path) for path in part], parts):
            yield from seen


def _taken_over(
    found: ReadFile, record: FileRecord, stamp: FileStamp, greys: GreySigStore, thumbs: ThumbStore
) -> tuple[HashResult, MediaExtract | None]:
    facts = CODEC.real(json.loads(found.facts))
    extract = CODEC.real(json.loads(found.extract))
    if extract is not None:
        extract.path = record.path
    if not record.is_type_sure:  # the bytes are the same, so what they told is as well
        record = replace(
            record, file_type=found.file_type, misnamed=found.file_type != type_by_name(record.path),
            is_type_sure=True,
        )
    result = HashResult(record=_stamped(record, stamp), rgb32=found.rgb32, **facts)
    if found.grey128 is not None:
        result.grey128 = greys.add(found.grey128)
        result.thumb = PictureLater(result.record, result.sha256, thumbs)
    return result, extract


def _stamped(record: FileRecord, stamp: FileStamp) -> FileRecord:
    """As ``scanner.hasher`` stamps the record of a file that it reads."""
    return replace(
        record, mtime_ns=stamp.mtime_ns, file_id=(stamp.number, stamp.created_ns), size=stamp.size, stamp=stamp
    )


_WITHOUT_PICTURE = frozenset({"mp4", "mov", "gif", "skip"})
# Set by the walk, or kept beside the text.
_NOT_IN_TEXT = frozenset({"record", "rgb32", "grey128", "thumb"})


@dataclass
class Saver:
    """Hands what a scan reads to ``memory``, some hundred files at a time."""

    memory: Memory
    extracts: Mapping[Path, MediaExtract]
    waiting: list[HashResult] = field(default_factory=list)
    failed: int = 0

    def add(self, result: HashResult) -> None:
        if self.failed == _TRIES or not _can_be_known_again(result):
            return
        self.waiting.append(result)
        if len(self.waiting) % _SAVE_EVERY == 0:
            self.save()

    def save(self) -> None:
        """Files that exiftool has still to read wait for the next time."""
        ready, self.waiting, texts = self.waiting, [], []
        for result in ready:
            extract = self.extracts.get(result.record.path)
            if extract is None and result.record.file_type != "skip":
                self.waiting.append(result)
            elif extract is None or not extract.extraction_errors:
                try:
                    texts.append(self._as_text(result))
                except (OSError, IndexError, RuntimeError) as error:
                    logger.warning("Not saved for the next scan: {}", error)
        if texts and self.failed < _TRIES:
            self.failed = 0 if self.memory.keep(texts) else self.failed + 1

    def _as_text(self, result: HashResult) -> ReadFile:
        extract = self.extracts.get(result.record.path)
        facts = {
            name: CODEC.plain(getattr(result, name))
            for name in CODEC.fields()["HashResult"] if name not in _NOT_IN_TEXT
        }
        return ReadFile(
            str(result.record.path), _text(result.record.stamp), result.record.file_type,
            json.dumps({"dict": [[name, value] for name, value in facts.items()]}),
            json.dumps(CODEC.plain(extract)),
            result.rgb32, None if result.grey128 is None else result.grey128.bytes(),
        )


def _can_be_known_again(result: HashResult) -> bool:
    record = result.record
    if record.stamp is None or not record.is_type_sure or not _can_be_text(record.path):
        return False
    if record.file_type in _WITHOUT_PICTURE:
        return True
    if record.file_type == "raw" and result.phash is None:
        return is_no_raw(record.path)
    return None not in (result.phash, result.rgb32, result.grey128, result.thumb)


def _can_be_text(path: Path) -> bool:
    """A name can hold half a character; a database takes no such text."""
    try:
        str(path).encode()
    except UnicodeEncodeError:
        return False
    return True


def _text(stamp: FileStamp) -> str:
    """The number of a file can be larger than what SQLite takes for one."""
    return " ".join(map(str, stamp))
