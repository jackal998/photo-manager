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

from infrastructure.app_data import app_data_root
from infrastructure.copies_facts import end_of_copies, open_to_read, read_copies
from scanner.hasher import compute_sha256

VERSION = 1

# So many files are written down together before the first of them goes. A disk takes some
# milliseconds to say that a line is really on it, and 12,000 waits are minutes.
TOGETHER = 50

_FACTS_SQL = """
SELECT source_path, source_hash, file_size_bytes, shot_date, creation_date, mtime, outcome
FROM migration_manifest
"""


def record_path() -> Path:
    return app_data_root() / "history" / "deleted-files.jsonl"


class DeletedFiles:
    """The record of one run, for the files ``order``, asked for in that order.

    ``stays`` names for a file the one that stays, and why the first is a copy of it. None
    takes both from the list, and leaves them empty where the list does not know."""

    def __init__(
        self, list_path: str, order: Sequence[str], stays: Mapping[str, tuple[str, str]] | None = None
    ) -> None:
        self._order = order
        self._turn = {path: at for at, path in enumerate(order)}
        self._facts = _facts_of(list_path, order, stays) if order else {}
        self._run = uuid.uuid4().hex[:12]
        self._tried: set[str] = set()
        # The line of each file that has no outcome yet.
        self._open: dict[str, str] = {}
        self._file: int | None = None

    def is_written(self, path: str) -> bool:
        """Whether ``path`` is in the record, on the disk. Writes it, with those that follow."""
        if path not in self._tried:
            at = self._turn[path]
            some = [one for one in self._order[at : at + TOGETHER] if one not in self._tried]
            self._tried.update(some)
            ids = {one: f"{self._run}-{self._turn[one]}" for one in some}
            try:
                self._write([{"event": "going", "id": ids[one], **self._line_of(one)} for one in some])
                os.fsync(self._file)
                self._open.update(ids)
            except OSError as error:
                logger.error("The record of deleted files cannot be written: {}", error)
        return path in self._open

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
            {"event": "gone", "id": self._open.pop(path)}
            if reason is None
            else {"event": "stayed", "id": self._open.pop(path), "reason": reason}
            for path, reason in reasons.items()
        ]
        try:
            self._write(lines)
        except OSError as error:  # the first line is there: nothing is lost
            logger.warning("What became of a file is not in the record: {}", error)

    def _line_of(self, path: str) -> dict[str, Any]:
        facts = self._facts.get(path, {})
        size, sha256 = facts.get("bytes"), facts.get("sha256")
        try:
            now = os.stat(path)
            if now.st_size != size or not _is_same_time(facts.get("modified"), now.st_mtime):
                size, sha256 = now.st_size, compute_sha256(Path(path))
        except OSError:  # it is away, and will not be deleted
            pass
        return {"path": path, **facts, "bytes": size, "sha256": sha256}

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


def _line(value: dict[str, Any]) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False).encode() + b"\n"
    except UnicodeEncodeError:  # half a character in a name: Windows allows it
        return json.dumps(value).encode() + b"\n"


def _open_to_add(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    file = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    # A line that was cut off by a crash must not swallow the next one.
    if (size := os.fstat(file).st_size) and os.lseek(file, size - 1, os.SEEK_SET) >= 0 and os.read(file, 1) != b"\n":
        os.write(file, b"\n")
    return file


def _is_same_time(listed: str | None, now: float) -> bool:
    try:
        return listed is not None and abs(datetime.fromisoformat(listed).timestamp() - now) < 1
    except ValueError:
        return False


def _facts_of(
    list_path: str, paths: Collection[str], stays: Mapping[str, tuple[str, str]] | None
) -> dict[str, dict[str, Any]]:
    with closing(open_to_read(list_path)) as conn:
        rows = {row[0]: row[1:] for row in conn.execute(_FACTS_SQL)}
    if stays is None:
        stays = _staying(list_path, set(paths), rows)
    facts = {}
    for path in paths:
        sha256, size, taken, created, modified, _ = rows[path]
        kept, kind = stays.get(path, (None, None))
        facts[path] = {
            "bytes": size,
            "sha256": sha256,
            "taken": taken,
            "created": created,
            "modified": modified,
            "copy": kind,
            "stays": {"path": kept, "sha256": rows[kept][0]} if kept else None,
        }
    return facts


def _staying(list_path: str, paths: set[str], rows: Mapping[str, tuple]) -> dict[str, tuple[str, str]]:
    """What the scan wrote down, as far as that file really stays."""
    copies = read_copies(list_path) or {}
    leaving = paths | {path for path, row in rows.items() if row[-1] == "deleted"}
    ends = {path: end_of_copies(path, copies, leaving) for path in paths if path in copies}
    return {path: end for path, end in ends.items() if end is not None and end[0] in rows}
