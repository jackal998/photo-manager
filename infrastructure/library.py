"""The library: every photo and video under a number that stays, and what people said about it.

The list of a scan is replaced by the next one and knows a file by its path. Here one picture is
one photo, however many copies of it there are, and it keeps its number when a file is moved,
renamed, or given another rating. docs/library/library-file.md describes the files.

Nothing here opens a photo or video.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from datetime import date, datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
from types import MappingProxyType
from typing import Any, NamedTuple
from urllib.parse import quote

from loguru import logger

from infrastructure.app_data import app_data_root

VERSION = 1
PERSON = "person"

_CREATE = """
-- said: so many bytes of the text file are in here. What comes after them was said, and not written here.
CREATE TABLE about (changes INTEGER NOT NULL, said INTEGER NOT NULL);
INSERT INTO about VALUES (0, 0);
-- What is shown of a photo is taken from one of its files. None is there: is_here is 0.
CREATE TABLE photo (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    is_here INTEGER NOT NULL DEFAULT 0,
    sha256  TEXT,
    kind    TEXT,     -- 'photo' or 'video'
    taken   TEXT,     -- local time, '2024-04-01T10:22:31'
    width   INTEGER,
    height  INTEGER,
    lat     REAL,
    lon     REAL,
    live    TEXT);    -- the same on a Live Photo and its clip
CREATE INDEX photo_by_time ON photo (is_here, taken DESC, id DESC);
CREATE TABLE file (
    path     TEXT    PRIMARY KEY,
    photo    INTEGER NOT NULL REFERENCES photo (id),
    size     INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    sha256   TEXT    NOT NULL,
    picture  TEXT,    -- fingerprint without the metadata; NULL when there is none
    kind     TEXT    NOT NULL,
    taken    TEXT,
    width    INTEGER,
    height   INTEGER,
    lat      REAL,
    lon      REAL,
    live     TEXT) WITHOUT ROWID;
CREATE INDEX file_by_photo ON file (photo);
-- Every content a photo ever had, by SHA-256 and by fingerprint. A file that comes back is known.
CREATE TABLE known (content TEXT PRIMARY KEY, photo INTEGER NOT NULL REFERENCES photo (id)) WITHOUT ROWID;
CREATE INDEX known_by_photo ON known (photo);
CREATE TABLE label (
    photo  INTEGER NOT NULL REFERENCES photo (id),
    said   TEXT    NOT NULL,
    by     TEXT    NOT NULL,
    is_so  INTEGER NOT NULL,   -- 0: a person took it away, and it stays away
    at     REAL    NOT NULL,   -- seconds since 1970
    PRIMARY KEY (photo, said, by)) WITHOUT ROWID;
"""
# The newest copies, and from before them the newest one of each month.
_COPIES, _MONTHS = 5, 6
# The app itself and Windows need room on this disk too.
_ROOM_LEFT = 1024**3


class SeenFile(NamedTuple):
    """A file as a scan saw it. The names are those of the table ``file``."""

    path: str
    size: int
    mtime_ns: int
    sha256: str
    picture: str | None
    kind: str
    taken: str | None = None
    width: int | None = None
    height: int | None = None
    lat: float | None = None
    lon: float | None = None
    live: str | None = None


_COLUMNS = ", ".join(SeenFile._fields)


class _Row(NamedTuple):
    photo: int
    file: SeenFile


class _Empty(sqlite3.DatabaseError):
    """A file without anything in it, as a full disk or a broken-off copy leaves it."""


class NewerLibrary(Exception):
    """A newer version of the app made the library. It must not be changed by this one."""


class Library:
    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or app_data_root() / "library"
        self.path = self.folder / "library.sqlite"
        self.said_path = self.folder / "said.jsonl"
        self.copies = self.folder / "copies"

    @property
    def is_there(self) -> bool:
        """False before the first scan."""
        return self.path.exists() or self.said_path.exists() or bool(self._copies())

    # --- Files ----------------------------------------------------------------------------

    def keep(self, files: Iterable[SeenFile], gone: Collection[str] = (), now_at: Mapping[str, str] = MappingProxyType({})) -> None:
        """Take over what a scan saw: each file is given to its photo, a known one or a new one. The
        photos of files that are ``gone`` keep their number and their names. ``now_at``: the path, as it is
        called in ``files``, of a file that is in the library under another one."""
        seen = {one.path: one for one in files}
        with self._writing() as db:
            rows = {row[1]: _Row(row[0], SeenFile._make(row[1:])) for row in db.execute(f"SELECT photo, {_COLUMNS} FROM file")}  # noqa: S608
            left = set()
            for old, new in now_at.items():
                if old in rows and new not in rows:
                    rows[new] = rows[old]._replace(file=rows[old].file._replace(path=new))
                    db.execute("UPDATE file SET path = ? WHERE path = ?", (new, old))
            for path in (*gone, *now_at):
                if path in rows:
                    left.add(rows.pop(path).photo)
                    db.execute("DELETE FROM file WHERE path = ?", (path,))
            changed = {path: one for path, one in seen.items() if path not in rows or rows[path].file != one}
            if changed:
                photos = _Given(db, seen, rows).photos
                left |= {rows[path].photo for path in changed if path in rows} | {photos[path] for path in changed}
                db.executemany(
                    f"INSERT OR REPLACE INTO file (photo, {_COLUMNS}) VALUES ({', '.join('?' * (1 + len(SeenFile._fields)))})",  # noqa: S608
                    [(photos[path], *one) for path, one in changed.items()],
                )
                db.executemany(
                    "INSERT OR REPLACE INTO known VALUES (?, ?)",
                    {(content, photos[path]) for path, one in changed.items() for content in (one.sha256, one.picture) if content},
                )
            _show(db, left)

    def paths(self) -> list[str]:
        """Of every file that was there when somebody looked last."""
        with self._reading() as db:
            return [path for path, in db.execute("SELECT path FROM file")]

    def pictures_wanted(self) -> list[tuple[int, str]]:
        """Each photo that is there, the newest first, and the content its small picture shows."""
        with self._reading() as db:
            return db.execute("SELECT id, sha256 FROM photo WHERE is_here = 1 ORDER BY taken DESC, id DESC").fetchall()

    def timeline(self) -> tuple[int, list[tuple[int, str, str, str | None, int | None, int | None]]]:
        """The number of changes, and every photo that is there: number, content, kind, date, width and height. The
        newest first, those without a date last. The clip of a Live Photo is not one of them: its photo is."""
        with self._reading() as db:
            return db.execute("SELECT changes FROM about").fetchone()[0], db.execute(
                "SELECT id, sha256, kind, taken, width, height FROM photo WHERE is_here = 1 AND NOT (kind = 'video' AND live IN"
                " (SELECT live FROM photo WHERE is_here = 1 AND kind = 'photo' AND live IS NOT NULL))"
                " ORDER BY taken DESC, id DESC").fetchall()

    def changes(self) -> int:
        with self._reading() as db:
            return db.execute("SELECT changes FROM about").fetchone()[0]

    def taken(self, photo: int) -> str | None:
        with self._reading() as db:
            row = db.execute("SELECT taken FROM photo WHERE id = ?", (photo,)).fetchone()
            return row[0] if row else None

    def files_of(self, photo: int) -> tuple[str | None, list[SeenFile]]:
        """The content its small picture shows, and the files of a photo that are there."""
        with self._reading() as db:
            row = db.execute("SELECT sha256 FROM photo WHERE id = ?", (photo,)).fetchone()
            files = db.execute(f"SELECT {_COLUMNS} FROM file WHERE photo = ? ORDER BY path", (photo,))  # noqa: S608
            return (row[0] if row else None), [SeenFile._make(one) for one in files]

    # --- What people said -----------------------------------------------------------------

    def say(self, photos: Collection[int], said: str, is_so: bool = True) -> None:
        """A person gives photos a name, or takes it away. On the disk in the text file first."""
        with self._writing() as db:
            now = datetime.now().astimezone()
            lines = []
            for photo in photos:
                contents = [content for content, in db.execute("SELECT content FROM known WHERE photo = ?", (photo,))]
                if not contents:
                    raise KeyError(photo)
                lines.append({"v": VERSION, "at": now.isoformat(timespec="seconds"), "event": "label", "photo": photo, "contents": contents,
                              "said": said, "is_so": is_so})
            size = _add_lines(self.said_path, lines)
            _say(db, photos, said, is_so, now.timestamp())
            db.execute("UPDATE about SET said = ?", (size,))

    def labels(self, photo: int) -> list[str]:
        with self._reading() as db:
            return [said for said, in db.execute(
                "SELECT said FROM label WHERE photo = ? AND by = ? AND is_so = 1 ORDER BY said", (photo, PERSON))]

    # --- Opening, and what is left when the file is damaged or gone --------------------------

    @contextmanager
    def _reading(self) -> Iterator[sqlite3.Connection]:
        with self._noticing_damage(), closing(self._open()) as db:
            if db.execute("SELECT said FROM about").fetchone()[0] != _size(self.said_path):
                with _change(db):
                    self._catch_up(db)
            yield db

    @contextmanager
    def _writing(self) -> Iterator[sqlite3.Connection]:
        with self._noticing_damage(), closing(self._open()) as db, _change(db):
            self._catch_up(db)
            yield db

    def _catch_up(self, db: sqlite3.Connection) -> None:
        """What was said and is not in here: the app or the computer stopped in between, or this is a copy."""
        done, size = db.execute("SELECT said FROM about").fetchone()[0], _size(self.said_path)
        if done == size:
            return
        for line in _lines(self.said_path, done if done < size else 0):  # smaller: it is another file
            _say_again(db, line)
        db.execute("UPDATE about SET said = ?", (size,))

    @contextmanager
    def _noticing_damage(self) -> Iterator[None]:
        """What fails fails, and the next one who asks gets the library as it was copied last."""
        try:
            yield
        except sqlite3.DatabaseError as error:
            if is_damage(error):
                self._put_aside(error)
            raise

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """One window of the app at a time. The lock goes with the program that holds it."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.folder / "lock", timeout=60, isolation_level=None)) as lock:
            lock.execute("BEGIN EXCLUSIVE")
            yield

    def _open(self) -> sqlite3.Connection:
        if self.path.exists():
            try:
                return _connected(self.path)
            except sqlite3.DatabaseError as error:
                if not is_damage(error):  # in use, or the disk is full
                    raise
                self._put_aside(error)
        self._make_again()
        return _connected(self.path)

    def _put_aside(self, error: Exception) -> None:
        """One damaged file is kept, for somebody who knows how to read it."""
        with self._alone():
            if not self.path.exists() or _is_whole(self.path):  # another window of the app was quicker
                return
            logger.error("The library file is damaged and is made again: {}", error)
            try:
                self._without_leftovers()
                os.replace(self.path, self.path.with_name("damaged.sqlite"))
            except OSError as trouble:  # somebody is still reading it
                logger.warning("The damaged library stays for now: {}", trouble)

    def _without_leftovers(self) -> None:
        """What belongs to another library.sqlite would damage the next one."""
        for end in ("-wal", "-shm"):
            self.path.with_name(self.path.name + end).unlink(missing_ok=True)

    def _make_again(self) -> None:
        """From the newest copy that is whole. What was said since then is in the text file."""
        with self._alone():
            if self.path.exists():  # another window of the app was quicker
                return
            part = self.folder / "library.part"
            part.unlink(missing_ok=True)
            for copy in self._copies():
                shutil.copyfile(copy, part)
                if _is_whole(part):
                    break
                logger.error("A copy of the library is damaged: {}", copy.name)
                part.unlink()
            if not part.exists():
                with closing(sqlite3.connect(part)) as db:
                    db.executescript(f"BEGIN; {_CREATE} PRAGMA user_version = {VERSION}; COMMIT;")
            _on_disk(part)
            self._without_leftovers()
            os.replace(part, self.path)

    # --- Copies ---------------------------------------------------------------------------

    def copy(self, today: date | None = None) -> bool:
        """A copy for today, looked through, when the library has changed since the last one."""
        if not self.path.exists():
            return False
        day = (today or date.today()).isoformat()
        with self._reading() as db, self._alone():
            copies = self._copies()
            if copies and _changes(copies[0]) == db.execute("SELECT changes FROM about").fetchone()[0]:
                return False
            self.copies.mkdir(exist_ok=True)
            if shutil.disk_usage(self.copies).free < _ROOM_LEFT + self.path.stat().st_size:
                logger.warning("The disk is too full for a copy of the library")
                return False
            part = self.copies / "new.part"
            part.unlink(missing_ok=True)
            db.execute("VACUUM INTO ?", (str(part),))
            if not _is_whole(part):
                part.unlink()
                logger.error("The copy of the library is damaged; the older copies stay")
                return False
            _on_disk(part)
            os.replace(part, self.copies / f"library-{day}.sqlite")
            self._thin_out()
            return True

    def _copies(self) -> list[Path]:
        """The newest first. The clock of a computer can be wrong, so the number of changes counts."""
        return sorted(self.copies.glob("library-????-??-??.sqlite"), key=lambda one: (_changes(one), one.name), reverse=True)

    def _thin_out(self) -> None:
        copies = self._copies()
        months: dict[str, Path] = {}
        for copy in copies[_COPIES:]:
            months.setdefault(copy.stem[:-3], copy)
        for copy in set(copies[_COPIES:]) - set(list(months.values())[:_MONTHS]):
            copy.unlink(missing_ok=True)


class _Given:
    """To which photo each seen file belongs.

    Files with the same bytes, or the same fingerprint of the picture, are one photo. In this order:
    the photo a file had when it has not changed; a photo that once had this content and has no
    other now; for a file whose picture was changed at its place, the photo it had when its date is
    the same. Everything else is new. So two pictures that differ are never one photo."""

    def __init__(self, db: sqlite3.Connection, seen: dict[str, SeenFile], rows: dict[str, _Row]) -> None:
        self._db = db
        others = {path: row.file for path, row in rows.items() if path not in seen}
        everything = others | seen
        pictures = {one.sha256: one.picture for one in everything.values() if one.picture}
        groups: dict[str, list[SeenFile]] = defaultdict(list)
        for one in everything.values():
            groups[one.picture or pictures.get(one.sha256) or one.sha256].append(one)
        known = dict(db.execute("SELECT content, photo FROM known"))

        given: dict[str, int] = {}
        joined: dict[int, int] = {}

        def give(ways: Callable[[SeenFile], Iterable[int | None]], keys: Iterable[str], taken: set[int]) -> None:
            """Each group without a photo takes the oldest it may have by ``ways``."""
            for key in keys:
                if key in given:
                    continue
                possible = {_last(joined, photo) for one in groups[key] for photo in ways(one) if photo is not None}
                possible = possible.difference(taken)
                if possible:
                    given[key] = min(possible)
                    joined.update((photo, given[key]) for photo in possible if photo != given[key])
                    taken.update(possible)

        def unchanged(one: SeenFile) -> Iterable[int | None]:
            row = rows.get(one.path)
            return [row.photo] if row is not None and row.file.sha256 == one.sha256 else []

        # A photo that has one of its files as it was is not given to another picture.
        now = [key for key, files in groups.items() if any(one.path in seen for one in files)]
        taken: set[int] = set()
        give(unchanged, now, taken)
        # Files that were not looked at this time can have the fingerprint of an older version of the app. They
        # stay where they are, also when their copy, looked at now, is in a group of its own.
        give(unchanged, groups.keys() - set(now), set())
        taken = {_last(joined, photo) for photo in given.values()}
        give(lambda one: (known.get(one.sha256), known.get(one.picture)), now, taken)
        give(lambda one: [rows[one.path].photo] if one.path in rows and _is_edited(rows[one.path], one) else [], now, taken)
        for key in groups:
            if key not in given:
                given[key] = db.execute("INSERT INTO photo DEFAULT VALUES").lastrowid
        self.photos = {one.path: _last(joined, given[key]) for key, files in groups.items() for one in files}
        for photo in joined:
            self._join(photo, _last(joined, photo))

    def _join(self, photo: int, into: int) -> None:
        """Two photos turned out to be one picture."""
        for table in ("file", "known"):
            self._db.execute(f"UPDATE {table} SET photo = ? WHERE photo = ?", (into, photo))  # noqa: S608
        _pass_on(self._db, photo, into)


def _last(joined: dict[int, int], photo: int) -> int:
    while photo in joined:
        photo = joined[photo]
    return photo


def _is_edited(row: _Row, now: SeenFile) -> bool:
    return now.taken is not None and row.file.taken == now.taken and row.file.kind == now.kind


def _show(db: sqlite3.Connection, photos: Collection[int]) -> None:
    """Take what is shown of ``photos`` from the best of their files that are there."""
    for photo in photos:
        files = [SeenFile._make(row) for row in db.execute(
            f"SELECT {_COLUMNS} FROM file WHERE photo = ?", (photo,))]  # noqa: S608
        if not files:
            db.execute("UPDATE photo SET is_here = 0 WHERE id = ?", (photo,))
            continue
        # A copy can have lost its date, and a later date is the one of a program.
        best = min(files, key=lambda one: (one.taken is None, one.taken or "", one.path))
        placed = next((one for one in files if one.lat is not None), best)
        live = next((one.live for one in files if one.live), None)
        db.execute(
            "UPDATE photo SET is_here = 1, sha256 = ?, kind = ?, taken = ?, width = ?, height = ?, lat = ?, lon = ?,"
            " live = ? WHERE id = ?",
            (best.sha256, best.kind, best.taken, best.width, best.height, placed.lat, placed.lon, live, photo),
        )


def _say(db: sqlite3.Connection, photos: Iterable[int], said: str, is_so: bool, at: float) -> None:
    db.executemany("INSERT OR REPLACE INTO label VALUES (?, ?, ?, ?, ?)", [(photo, said, PERSON, is_so, at) for photo in photos])


def _pass_on(db: sqlite3.Connection, photo: int, into: int) -> None:
    """A photo ends, and another one takes over what was said about it. What was said last counts."""
    db.execute(
        "INSERT INTO label SELECT ?, said, by, is_so, at FROM label WHERE photo = ? ON CONFLICT (photo, said, by)"
        " DO UPDATE SET is_so = excluded.is_so, at = excluded.at WHERE excluded.at > at", (into, photo))
    db.execute("DELETE FROM label WHERE photo = ?", (photo,))
    db.execute("DELETE FROM photo WHERE id = ?", (photo,))


def _say_again(db: sqlite3.Connection, line: dict[str, Any]) -> None:
    """A line of the text file. The number says which photo, and the contents that the photo had then are its own."""
    try:
        if line["event"] != "label":
            return
        contents, said, is_so, number = set(line["contents"]), str(line["said"]), bool(line["is_so"]), int(line["photo"])
        at = datetime.fromisoformat(line["at"]).timestamp()
        known = dict(db.execute(f"SELECT content, photo FROM known WHERE content IN ({', '.join('?' * len(contents))})", [*contents]))  # noqa: S608
    except (KeyError, TypeError, ValueError, sqlite3.Error):
        return
    db.execute("INSERT OR IGNORE INTO photo (id) VALUES (?)", (number,))
    db.executemany("INSERT OR REPLACE INTO known VALUES (?, ?)", [(content, number) for content in contents])
    _say(db, [number], said, is_so, at)
    for other in set(known.values()) - {number}:  # it was joined with this one, unless it has a picture of its own
        if db.execute("SELECT 1 FROM known WHERE photo = ?1 UNION ALL SELECT 1 FROM file WHERE photo = ?1", (other,)).fetchone() is None:
            _pass_on(db, other, number)


@contextmanager
def _change(db: sqlite3.Connection) -> Iterator[None]:
    db.execute("BEGIN IMMEDIATE")
    with db:
        before = db.total_changes
        yield
        if db.total_changes != before:
            db.execute("UPDATE about SET changes = changes + 1")


def _connected(path: Path) -> sqlite3.Connection:
    where = path.absolute().as_posix()
    uri = f"file://{'' if where.startswith('/') else '/'}{quote(where)}?mode=rw"  # never makes an empty one
    db = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise NewerLibrary(f"version {version}")
        if version == 0:
            raise _Empty
        db.execute("PRAGMA journal_mode = WAL")  # the page reads while a scan writes
        db.execute("SELECT changes FROM about").fetchone()
    except BaseException:
        db.close()
        raise
    return db


def is_damage(error: sqlite3.DatabaseError) -> bool:
    return isinstance(error, _Empty) or getattr(error, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def _is_whole(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(path)) as db:
            return (db.execute("PRAGMA user_version").fetchone()[0] != 0
                    and db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    except sqlite3.Error:
        return False


def _changes(path: Path) -> int:
    """-1 when it cannot be read."""
    try:
        with closing(sqlite3.connect(path)) as db:
            return db.execute("SELECT changes FROM about").fetchone()[0]
    except sqlite3.Error:
        return -1


def _on_disk(path: Path) -> None:
    with path.open("rb+") as handle:
        os.fsync(handle.fileno())


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _add_lines(path: Path, lines: list[dict[str, Any]]) -> int:
    """All of them or none. Returns the size of the file."""
    data = b"".join(json.dumps(line, ensure_ascii=False).encode() + b"\n" for line in lines)
    with path.open("ab+") as handle:
        size = handle.seek(0, os.SEEK_END)
        if size:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":  # the last time was cut off
                data = b"\n" + data
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except OSError:
            handle.truncate(size)
            raise
    return size + len(data)


def _lines(path: Path, start: int) -> Iterator[dict[str, Any]]:
    """A line that was cut off by a full disk is skipped."""
    with path.open("rb") as handle:
        handle.seek(start)
        for data in handle:
            try:
                line = json.loads(data)
            except ValueError:
                continue
            if isinstance(line, dict):
                yield line
