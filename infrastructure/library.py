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
    sha256  TEXT,     -- stays when the last file is gone, as does the next
    picture TEXT,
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
    live     TEXT,
    recipe   TEXT    NOT NULL) WITHOUT ROWID;  -- the way the fingerprint was made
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
    recipe: str = ""


_COLUMNS = ", ".join(SeenFile._fields)


class PhotoFacts(NamedTuple):
    """What a search asks of a photo that is there."""

    number: int
    sha256: str
    taken: str | None
    lat: float | None
    lon: float | None
    is_video: bool
    paths: list[str]


class _Row(NamedTuple):
    photo: int
    file: SeenFile


class _Empty(sqlite3.DatabaseError):
    """A file without anything in it, as a full disk or a broken-off copy leaves it."""


class NewerLibrary(Exception):
    """A newer version of the app made the library. It must not be changed by this one."""


# A photo or video that is there. The clip of a Live Photo is not one of its own: its photo is.
_SHOWN = (
    "is_here = 1 AND NOT (kind = 'video' AND live IS NOT NULL AND live IN"
    " (SELECT live FROM photo WHERE is_here = 1 AND kind = 'photo' AND live IS NOT NULL))"
)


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
            if any(path not in rows or rows[path].file != one for path, one in seen.items()):
                left |= self._give(db, seen, rows)
            _show(db, left)

    def _give(self, db: sqlite3.Connection, seen: dict[str, SeenFile], rows: dict[str, _Row]) -> set[int]:
        """Each file to its photo. Returns the photos that have other files now."""
        given = _Given(db, seen, rows)
        everything = {path: row.file for path, row in rows.items()} | seen
        changed = [
            (given.photos[path], one) for path, one in everything.items()
            if path not in rows or rows[path] != (given.photos[path], one)
        ]
        contents = {(content, photo) for photo, one in changed for content in (one.sha256, one.picture) if content}
        named = {photo for photo, in db.execute("SELECT DISTINCT photo FROM label")}
        known = dict(db.execute("SELECT content, photo FROM known"))
        self._note(db, [
            {"event": "joined", "photo": photo, "into": into} for photo, into in given.joined.items() if photo in named
        ] + [
            {"event": "contents", "photo": photo, "contents": sorted(content for content, whose in contents if whose == photo)}
            for photo in sorted({whose for content, whose in contents if known.get(content) != whose} & (
                named | {into for photo, into in given.joined.items() if photo in named}))
        ])
        for photo, into in given.joined.items():
            _join(db, photo, into)
        db.executemany(
            f"INSERT OR REPLACE INTO file (photo, {_COLUMNS}) VALUES ({', '.join('?' * (1 + len(SeenFile._fields)))})",  # noqa: S608
            [(photo, *one) for photo, one in changed],
        )
        db.executemany("INSERT OR REPLACE INTO known VALUES (?, ?)", contents)
        return {rows[one.path].photo for _, one in changed if one.path in rows} | {photo for photo, _ in changed}

    def paths(self) -> list[str]:
        """Of every file that was there when somebody looked last."""
        with self._reading() as db:
            return [path for path, in db.execute("SELECT path FROM file")]

    def pictures_wanted(self) -> list[tuple[int, str]]:
        """Each photo that is there, the newest first, and the content its small picture shows."""
        with self._reading() as db:
            return db.execute(f"SELECT id, sha256 FROM photo WHERE {_SHOWN} ORDER BY taken DESC, id DESC").fetchall()  # noqa: S608

    def timeline(self) -> tuple[int, list[tuple[int, str, str, str | None, int | None, int | None]]]:
        """The number of changes, and every photo that is there: number, content, kind, date, width and height. The
        newest first, those without a date last."""
        with self._reading() as db:
            return db.execute("SELECT changes FROM about").fetchone()[0], db.execute(
                f"SELECT id, sha256, kind, taken, width, height FROM photo WHERE {_SHOWN}"  # noqa: S608
                " ORDER BY taken DESC, id DESC").fetchall()

    def changes(self) -> int:
        with self._reading() as db:
            return db.execute("SELECT changes FROM about").fetchone()[0]

    def count(self) -> int:
        """The photos and videos that are there."""
        with self._reading() as db:
            return db.execute(f"SELECT count(*) FROM photo WHERE {_SHOWN}").fetchone()[0]  # noqa: S608

    def taken(self, photo: int) -> str | None:
        with self._reading() as db:
            row = db.execute("SELECT taken FROM photo WHERE id = ?", (photo,)).fetchone()
            return row[0] if row else None

    def paths_of_all(self) -> dict[int, list[str]]:
        """The files of every photo."""
        found: dict[int, list[str]] = {}
        with self._reading() as db:
            for photo, path in db.execute("SELECT photo, path FROM file"):
                found.setdefault(photo, []).append(path)
        return found

    def facts_of_all(self) -> list[PhotoFacts]:
        """Every photo that is there."""
        paths = self.paths_of_all()
        with self._reading() as db:
            rows = db.execute(f"SELECT id, sha256, taken, lat, lon, kind = 'video' FROM photo WHERE {_SHOWN}").fetchall()  # noqa: S608
        return [PhotoFacts(*row[:5], bool(row[5]), paths.get(row[0], [])) for row in rows]

    def files_of(self, photo: int) -> tuple[str | None, list[SeenFile]]:
        """The content its small picture shows, and the files of a photo that are there."""
        with self._reading() as db:
            db.execute("BEGIN")  # both of the same moment, also while a scan is stored
            row = db.execute("SELECT sha256 FROM photo WHERE id = ?", (photo,)).fetchone()
            files = db.execute(f"SELECT {_COLUMNS} FROM file WHERE photo = ? ORDER BY path", (photo,))  # noqa: S608
            return (row[0] if row else None), [SeenFile._make(one) for one in files]

    # --- What people said -----------------------------------------------------------------

    def say(self, photos: Collection[int], said: str, is_so: bool = True) -> None:
        """A person gives photos a name, or takes it away. On the disk in the text file first."""
        with self._writing() as db:
            # Never before what was said last: a clock can be put back, and the newest counts.
            last, = db.execute("SELECT coalesce(max(at), 0) FROM label").fetchone()
            now = datetime.fromtimestamp(max(datetime.now().timestamp(), last)).astimezone()
            lines = []
            for photo in photos:
                contents = [content for content, in db.execute("SELECT content FROM known WHERE photo = ?", (photo,))]
                if not contents:
                    raise KeyError(photo)
                lines.append({"event": "label", "photo": photo, "contents": contents, "said": said, "is_so": is_so})
            self._note(db, lines, now)
            _say(db, photos, said, is_so, now.timestamp())

    def _note(self, db: sqlite3.Connection, events: list[dict[str, Any]], now: datetime | None = None) -> None:
        """In the text file first. When the app stops before it is in the library, the next one who opens it takes it over."""
        if events:
            at = (now or datetime.now().astimezone()).isoformat(timespec="milliseconds")
            db.execute("UPDATE about SET said = ?", (_add_lines(self.said_path, [{"v": VERSION, "at": at, **one} for one in events]),))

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
        is_other = size < done  # it was deleted, or is one of before
        for line in _lines(self.said_path, 0 if is_other else done):
            _say_again(db, line)
        db.execute("UPDATE about SET said = ?", (size,))
        if is_other:
            self._note(db, [
                {"event": "label", "photo": photo, "said": said, "is_so": bool(is_so), "at": _iso(at), "contents": [
                    content for content, in db.execute("SELECT content FROM known WHERE photo = ?", (photo,))]}
                for photo, said, is_so, at in db.execute("SELECT photo, said, is_so, at FROM label ORDER BY at").fetchall()
            ])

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
    """To which photo each file belongs: ``photos``, and which photos turned out to be one: ``joined``.

    Files with the same bytes, or the same fingerprint of the picture, are one photo. In this order:
    the photo a file had when it has not changed; the photo that had this content last; for a file whose
    picture was changed at its place, the photo it had when its date is the same; a photo that had this
    content once. Everything else is new. So two pictures that differ are never one photo."""

    def __init__(self, db: sqlite3.Connection, seen: dict[str, SeenFile], rows: dict[str, _Row]) -> None:
        others = {path: row.file for path, row in rows.items() if path not in seen}
        everything = others | seen
        pictures = {one.sha256: one.picture for one in everything.values() if one.picture}
        groups: dict[str, list[SeenFile]] = defaultdict(list)
        for one in everything.values():
            groups[one.picture or pictures.get(one.sha256) or one.sha256].append(one)
        self.joined: dict[int, int] = {}
        given: dict[str, int] = {}
        taken: set[int] = set()

        def give(ways: Callable[[SeenFile], Iterable[int | None]], keys: Iterable[str], is_one: bool, but: Collection[int]) -> None:
            """Each group without a photo takes the oldest it may have by ``ways``. ``is_one``: all of these show
            the picture of the group now, so they are one photo."""
            for key in keys:
                if key in given:
                    continue
                possible = {_last(self.joined, photo) for one in groups[key] for photo in ways(one) if photo is not None}
                possible = possible.difference(but)
                if not possible:
                    continue
                given[key] = min(possible)
                taken.add(given[key])
                if is_one:
                    self.joined.update((photo, given[key]) for photo in possible if photo != given[key])
                    taken.update(possible)

        def unchanged(one: SeenFile) -> Iterable[int | None]:
            row = rows.get(one.path)
            return [row.photo] if row is not None and row.file.sha256 == one.sha256 else []

        # A photo that has one of its files as it was is not given to another picture.
        now = [key for key, files in groups.items() if any(one.path in seen for one in files)]
        give(unchanged, now, True, taken)
        # A file that was not looked at this time can have the fingerprint of an older version of the app. It stays
        # where it is, also when its copy, looked at now, is in a group of its own.
        recipes = {one.recipe for one in seen.values()}
        for key in groups.keys() - set(now):
            is_older = recipes.isdisjoint(one.recipe for one in groups[key])
            give(unchanged, [key], True, () if is_older else taken)
        shown: dict[str, int] = {}
        for sha256, picture, photo in db.execute("SELECT sha256, picture, id FROM photo ORDER BY is_here, id DESC"):
            shown.update({content: photo for content in (sha256, picture) if content})
        known = dict(db.execute("SELECT content, photo FROM known"))
        give(lambda one: (shown.get(one.sha256), shown.get(one.picture)), now, True, taken)
        give(lambda one: [rows[one.path].photo] if one.path in rows and _is_edited(rows[one.path], one) else [], now, False, taken)
        give(lambda one: [known.get(one.picture)], now, False, taken)
        give(lambda one: [known.get(one.sha256)], now, False, taken)
        for key in groups:
            if key not in given:
                given[key] = db.execute("INSERT INTO photo DEFAULT VALUES").lastrowid
        self.photos = {one.path: _last(self.joined, given[key]) for key, files in groups.items() for one in files}
        self.joined = {photo: _last(self.joined, photo) for photo in self.joined}


def _join(db: sqlite3.Connection, photo: int, into: int) -> None:
    """Two photos turned out to be one picture. What was said last counts."""
    for table in ("file", "known"):
        db.execute(f"UPDATE {table} SET photo = ? WHERE photo = ?", (into, photo))  # noqa: S608
    for said, is_so, at in db.execute("SELECT said, is_so, at FROM label WHERE photo = ?", (photo,)).fetchall():
        _say(db, [into], said, is_so, at)
    db.execute("DELETE FROM label WHERE photo = ?", (photo,))
    db.execute("DELETE FROM photo WHERE id = ?", (photo,))


# More than SQLite can count is no number of a photo.
_NUMBERS = 2**62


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
            "UPDATE photo SET is_here = 1, sha256 = ?, picture = ?, kind = ?, taken = ?, width = ?, height = ?, lat = ?, lon = ?,"
            " live = ? WHERE id = ?",
            (best.sha256, best.picture, best.kind, best.taken, best.width, best.height, placed.lat, placed.lon, live, photo),
        )


def _say(db: sqlite3.Connection, photos: Iterable[int], said: str, is_so: bool, at: float) -> None:
    db.executemany(
        "INSERT INTO label VALUES (?, ?, ?, ?, ?) ON CONFLICT (photo, said, by)"
        " DO UPDATE SET is_so = excluded.is_so, at = excluded.at WHERE excluded.at >= at",
        [(photo, said, PERSON, is_so, at) for photo in photos])


def _say_again(db: sqlite3.Connection, line: dict[str, Any]) -> None:
    """A line of the text file. What does not look like one is skipped."""
    match line:
        case {"event": "joined", "photo": int(number), "into": int(into)} if 0 < number < _NUMBERS and 0 < into < _NUMBERS and number != into:
            db.execute("INSERT OR IGNORE INTO photo (id) VALUES (?)", (into,))
            _join(db, number, into)
        case {"event": "label" | "contents", "photo": int(number), "contents": [*contents]} if 0 < number < _NUMBERS and all(
                isinstance(one, str) for one in contents):
            db.execute("INSERT OR IGNORE INTO photo (id) VALUES (?)", (number,))
            db.executemany("INSERT OR REPLACE INTO known VALUES (?, ?)", [(content, number) for content in contents])
            match line:
                case {"event": "label", "said": str(said), "is_so": bool(is_so), "at": str(at)}:
                    try:
                        _say(db, [number], said, is_so, datetime.fromisoformat(at).timestamp())
                    except (ValueError, OverflowError):
                        logger.warning("A line of what people said has no time that can be read")


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec="milliseconds")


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
    if not path.exists():
        return
    with path.open("rb") as handle:
        handle.seek(start)
        for data in handle:
            try:
                line = json.loads(data)
            except ValueError:
                continue
            if isinstance(line, dict):
                yield line
