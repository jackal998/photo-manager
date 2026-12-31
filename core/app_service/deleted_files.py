"""The record of every file the app has deleted: what it was, and which file stays.

A copy can be the only one with a good name or in a folder that says where it was taken.
The list of a scan is replaced by the next one; this record is only ever added to. The
format is described in docs/deleted-files.md, for the programs that read it later.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
from typing import Any
import uuid

from loguru import logger

from core.app_service.execute_places import Places
from infrastructure.app_data import app_data_root
from infrastructure.copies_facts import end_of_copies, open_to_read, read_copies
from scanner.hasher import compute_sha256

VERSION = 1

# So many files are written down together before the first of them goes. A disk takes some
# milliseconds to say that a line is really on it, and 12,000 waits are minutes.
TOGETHER = 50

# Size and date of a file, and of the one that stays in its place. None: it is not there.
_Look = tuple["tuple[int, float] | None", "tuple[int, float] | None"]

_FACTS_SQL = """
SELECT source_path, source_hash, file_size_bytes, shot_date, creation_date, mtime, outcome
FROM migration_manifest
"""


def record_path() -> Path:
    return app_data_root() / "history" / "deleted-files.jsonl"


class DeletedFiles:
    """The record of one run, for the files ``order``, asked for in that order.

    ``stays`` names for a file the one that stays, and why the first is a copy of it. None
    takes both from the list, and leaves them empty where the list does not know.
    ``places``: what is known to stay, and what lies on a drive that is away, is not looked at.
    Then the line of a copy does not say which file stays."""

    def __init__(
        self,
        list_path: str,
        order: Sequence[str],
        stays: Mapping[str, tuple[str, str]] | None = None,
        places: Places | None = None,
    ) -> None:
        self._places = places
        self._order = order
        self._turn = {path: at for at, path in enumerate(order)}
        self._listed, self._stays = _facts_of(list_path, order, stays) if order else ({}, {})
        self._run = uuid.uuid4().hex[:12]
        self._lines = 0
        # The line of each file that has no outcome yet, and how the files looked then.
        self._open: dict[str, tuple[str, _Look]] = {}
        # A file that stays in place of many is read once.
        self._hashes: dict[tuple[str, tuple[int, float]], str | None] = {}
        self._file: int | None = None

    def is_written(self, path: str) -> bool:
        """Whether ``path`` is in the record, on the disk, as it is now. Writes it, with those
        that follow and can be written down without reading a file."""
        look = self._look_at(path)
        if path in self._open and self._open[path][1] != look:
            self._end({path: "changed"})
        if path not in self._open:
            some = {path: look}
            at = self._turn[path] + 1
            for one in self._order[at : at + TOGETHER - 1] if self._is_as_listed(path, look) else ():
                if one not in self._open and not self._is_staying(one) and self._is_as_listed(one, found := self._look_at(one)):
                    some[one] = found
            self._begin(some)
        return path in self._open

    def _begin(self, looks: Mapping[str, _Look]) -> None:
        ids = {}
        for path in looks:
            self._lines += 1
            ids[path] = f"{self._run}-{self._lines}"
        try:
            self._write([{"event": "going", "id": ids[path], **self._line_of(path, look)} for path, look in looks.items()])
            os.fsync(self._file)
            self._open.update({path: (ids[path], look) for path, look in looks.items()})
        except OSError as error:
            logger.error("The record of deleted files cannot be written: {}", error)

    def ended(self, path: str, reason: str | None) -> None:
        """What became of ``path``: None when it is gone, or why it is still there."""
        if path in self._open:
            self._end({path: reason})

    def __enter__(self) -> DeletedFiles:
        return self

    def __exit__(self, error: type[BaseException] | None, *_: object) -> None:
        # Those whose turn did not come are still there. After an error nobody knows.
        if error is None:
            self._end(dict.fromkeys(self._open, "stopped"))
        self._close()

    def _close(self) -> None:
        if self._file is not None:
            os.close(self._file)
            self._file = None

    def _end(self, reasons: Mapping[str, str | None]) -> None:
        lines = [
            {"event": "gone", "id": self._open.pop(path)[0]}
            if reason is None
            else {"event": "stayed", "id": self._open.pop(path)[0], "reason": reason}
            for path, reason in reasons.items()
        ]
        try:
            self._write(lines)
        except OSError as error:  # the first line is there: nothing is lost
            logger.warning("What became of a file is not in the record: {}", error)

    def _is_staying(self, path: str) -> bool:
        return self._places is not None and self._places.reason_known(path) is not None

    def _original_of(self, path: str) -> str | None:
        """The file that stays, when it can be looked at."""
        kept, _ = self._stays.get(path, (None, None))
        return kept if kept is not None and (self._places is None or self._places.can_look_at(kept)) else None

    def _look_at(self, path: str) -> _Look:
        original = self._original_of(path)
        found = _size_and_time(original) if original else None
        if original and found is None and self._places is not None:
            self._places.reason_not_there(original)  # when its drive is away, it is not looked at again
        return _size_and_time(path), found

    def _is_as_listed(self, path: str, look: _Look) -> bool:
        original = self._original_of(path)
        return self._is_listed(path, look[0]) and (original is None or self._is_listed(original, look[1]))

    def _is_listed(self, path: str, now: tuple[int, float] | None) -> bool:
        listed = self._listed[path]
        return now is not None and now[0] == listed["bytes"] and _is_same_time(listed["modified"], now[1])

    def _hash_now(self, path: str, now: tuple[int, float]) -> str | None:
        """None for a file that cannot be read. It can still be possible to delete it."""
        if self._is_listed(path, now):
            return self._listed[path]["sha256"]
        if (path, now) not in self._hashes:
            try:
                self._hashes[path, now] = compute_sha256(Path(path))
            except OSError:
                self._hashes[path, now] = None
        return self._hashes[path, now]

    def _line_of(self, path: str, look: _Look) -> dict[str, Any]:
        now, kept_now = look
        line = {"path": path, **self._listed[path], "copy": None, "stays": None}
        if now is not None:
            line |= {"bytes": now[0], "sha256": self._hash_now(path, now)}
        if path in self._stays and kept_now is not None:
            kept, kind = self._stays[path]
            listed = self._listed[kept]["sha256"]
            # Another picture may have its name by now.
            if self._is_listed(kept, kept_now) or (listed and self._hash_now(kept, kept_now) == listed):
                line |= {"copy": kind, "stays": {"path": kept, "sha256": listed}}
        return line

    def _write(self, lines: list[dict[str, Any]]) -> None:
        if not lines:
            return
        if self._file is None:
            self._file = _open_to_add(record_path())
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        data = b"".join(_line({"v": VERSION, "at": now, **line}) for line in lines)
        if os.write(self._file, data) != len(data):  # the disk is full
            self._close()  # the next one starts on a new line
            raise OSError("only a part was written")


def _size_and_time(path: str) -> tuple[int, float] | None:
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_size, found.st_mtime


def _line(value: dict[str, Any]) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False).encode() + b"\n"
    except UnicodeEncodeError:  # half a character in a name: Windows allows it
        return json.dumps(value).encode() + b"\n"


def _open_to_add(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    file = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    try:
        # A line that was cut off by a crash must not swallow the next one.
        size = os.fstat(file).st_size
        if size and os.lseek(file, size - 1, os.SEEK_SET) >= 0 and os.read(file, 1) != b"\n":
            os.write(file, b"\n")
    except OSError:
        os.close(file)
        raise
    return file


def _is_same_time(listed: str | None, now: float) -> bool:
    try:
        return listed is not None and abs(datetime.fromisoformat(listed).timestamp() - now) < 1
    except ValueError:
        return False


def staying_of(list_path: str, paths: Collection[str]) -> dict[str, str]:
    """For each of ``paths`` the file that stays in its place, where the list names one.
    Looks at no file."""
    with closing(open_to_read(list_path)) as conn:
        rows = {row[0]: row[1:] for row in conn.execute(_FACTS_SQL)}
    return {path: kept for path, (kept, _) in _staying(list_path, set(paths), rows).items()}


def originals_of(list_path: str, paths: Collection[str]) -> set[str]:
    """The files that stay in place of ``paths``."""
    return set(staying_of(list_path, paths).values())


def _facts_of(
    list_path: str, paths: Collection[str], stays: Mapping[str, tuple[str, str]] | None
) -> tuple[dict[str, dict[str, Any]], Mapping[str, tuple[str, str]]]:
    """What the list says of these files and of those that stay, and which one stays for each."""
    with closing(open_to_read(list_path)) as conn:
        rows = {row[0]: row[1:] for row in conn.execute(_FACTS_SQL)}
    if stays is None:
        stays = _staying(list_path, set(paths), rows)
    facts = {}
    for path in {*paths, *(kept for kept, _ in stays.values())}:
        sha256, size, taken, created, modified, _ = rows[path]
        facts[path] = {"bytes": size, "sha256": sha256, "taken": taken, "created": created, "modified": modified}
    return facts, stays


def _staying(list_path: str, paths: set[str], rows: Mapping[str, tuple]) -> dict[str, tuple[str, str]]:
    """What the scan wrote down, as far as that file really stays."""
    copies = read_copies(list_path) or {}
    leaving = paths | {path for path, row in rows.items() if row[-1] == "deleted"}
    ends = {path: end_of_copies(path, copies, leaving) for path in paths if path in copies}
    return {path: end for path, end in ends.items() if end is not None and end[0] in rows}
