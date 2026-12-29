"""Reads photos and videos and keeps their traces in one file of its own.

Originals are opened for reading only. Everything is written into ``trial.sqlite``: a small
picture, the vectors and the shares of colours. The run can be stopped at any time and goes on
where it was. The order is mixed, so a part of the library is already a fair sample of it.
"""
from __future__ import annotations

from collections import Counter, deque
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import io
import os
from pathlib import Path
import random
import re
import sqlite3
import subprocess
import time

import numpy as np
from PIL import Image

from infrastructure.transcode_service import _resolve_media_tool
from scanner.hasher import ReadFailure, compute_from_bytes, read_for_record
from scanner.media import get_file_type, is_video
from scanner.thumbnail import THUMBNAIL_SIDE, thumbnail_from_image, turn_upright, with_transparency
from scanner.walker import FileRecord, scan_sources
from scanner.workers import default_hash_workers

COLOURS = ("red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "brown", "black", "grey", "white")
# Left and top of each part, as a share of the picture: the four corners and the middle.
PART_SIDE = 0.6
PARTS = ((0, 0), (0.4, 0), (0, 0.4), (0.4, 0.4), (0.2, 0.2))
_MOMENTS = (0.1, 0.5, 0.9)
_READERS = min(4, os.cpu_count() or 1)
_BATCH = 16
_TOOL_SECONDS = 60
_ISO_SPOT = re.compile(r"^([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)", re.MULTILINE)
# So many files in a row that cannot be opened mean that the drive is gone, not the files.
_GONE = 20

_SCHEMA = """
CREATE TABLE IF NOT EXISTS about (model TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS photo (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, taken TEXT,
    colours BLOB, state TEXT NOT NULL DEFAULT 'new',
    spot TEXT);  -- "lat,lon", empty when the file has none, NULL when nobody looked
CREATE TABLE IF NOT EXISTS picture (photo INTEGER, at INTEGER, jpeg BLOB NOT NULL, PRIMARY KEY (photo, at));
CREATE TABLE IF NOT EXISTS trace (
    photo INTEGER, at INTEGER, part INTEGER, vector BLOB NOT NULL, PRIMARY KEY (photo, at, part)) WITHOUT ROWID;
-- The letters in the picture, one line each; no row when nobody looked.
CREATE TABLE IF NOT EXISTS written (
    photo INTEGER PRIMARY KEY, text TEXT NOT NULL, original INTEGER NOT NULL DEFAULT 0);  -- 1 when the original was read too
"""


class DriveGone(Exception):
    """The photos cannot be reached any more."""


def open_store(folder: Path, model_name: str) -> sqlite3.Connection:
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "trial.sqlite", check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(_SCHEMA)
    if "spot" not in {row[1] for row in db.execute("PRAGMA table_info(photo)")}:
        # Made by an earlier version.
        db.execute("ALTER TABLE photo ADD COLUMN spot TEXT")
    if "original" not in {row[1] for row in db.execute("PRAGMA table_info(written)")}:
        db.execute("ALTER TABLE written ADD COLUMN original INTEGER NOT NULL DEFAULT 0")
    known = db.execute("SELECT model FROM about").fetchone()
    if known is None:
        with db:
            db.execute("INSERT INTO about VALUES (?)", (model_name,))
    elif known[0] != model_name:
        db.close()
        raise RuntimeError("These traces are of another model. Use another folder.")
    return db


def files_of(source: Path) -> list[tuple[str, str | None]]:
    """Path and date of every photo and video in a folder, or in the list of a scan.

    A list knows byte copies, so each content comes once.
    """
    if source.is_dir():
        return [(str(record.path), None) for record in scan_sources({"trial": source})]
    with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT source_path, source_hash, shot_date FROM migration_manifest WHERE outcome <> 'deleted'"
        ).fetchall()
    return list({content or path: (path, taken) for path, content, taken in rows}.values())


def add(db: sqlite3.Connection, files: list[tuple[str, str | None]]) -> None:
    files = sorted(files)
    random.Random(0).shuffle(files)
    with db:
        db.executemany("INSERT OR IGNORE INTO photo (path, taken) VALUES (?, ?)", files)


def read_spots(db: sqlite3.Connection, source: Path | None = None) -> None:
    """Where each photo and video was taken. Reads the head of a file only.

    The list of a scan knows which files have a coordinate; with it only those are opened.
    """
    waiting = db.execute("SELECT id, path FROM photo WHERE spot IS NULL AND state <> 'damaged' ORDER BY id").fetchall()
    if source is not None and source.is_file():
        with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as known:
            placed = {row[0] for row in known.execute("SELECT source_path FROM migration_manifest WHERE gps_present = 1")}
        with db:
            db.executemany("UPDATE photo SET spot = '' WHERE id = ?", [(photo,) for photo, path in waiting if path not in placed])
        waiting = [job for job in waiting if job[1] in placed]
    progress = _Progress("places", len(waiting))
    missing = 0
    with ThreadPoolExecutor(_READERS) as readers:
        for group in _groups(_in_order(readers, spot_of, waiting), _BATCH):
            with db:
                db.executemany("UPDATE photo SET spot = ? WHERE id = ?",
                               [(spot, photo) for (photo, _), spot in group if spot is not None])
            for _, spot in group:
                missing = missing + 1 if spot is None else 0
            progress.add(len(group), 0)
            if missing >= _GONE:
                raise DriveGone
    progress.end()


def spot_of(job: tuple[int, str]) -> str | None:
    """"lat,lon" of a file, "" without one, None when the file cannot be reached."""
    path = Path(job[1])
    if not path.is_file():
        return None
    if is_video(job[1]):
        ffprobe = _resolve_media_tool("ffprobe")
        told = _run([ffprobe, "-v", "error", "-show_entries", "format_tags", "-of", "default=nk=1:nw=1", str(path)]) if ffprobe else b""
        found = _ISO_SPOT.search(told.decode("utf-8", "replace"))
        return _spot(float(found[1]), float(found[2])) if found else ""
    try:
        with path.open("rb") as file:
            if file.read(4) in (b"II*\0", b"MM\0*"):  # a raw photo is a TIFF, its head is all that is needed
                file.seek(0)
                exif = Image.Exif()
                exif.load_from_fp(file)
            else:
                file.seek(0)
                with Image.open(file) as image:
                    exif = image.getexif()
            gps = exif.get_ifd(0x8825)
        degrees = [sum(float(part) / 60 ** at for at, part in enumerate(gps[tag])) for tag in (2, 4)]
        north, east = (str(gps.get(tag, "")).strip("\0 ").upper()[:1] for tag in (1, 3))
        return _spot(-degrees[0] if north == "S" else degrees[0], -degrees[1] if east == "W" else degrees[1])
    except Exception:  # pylint: disable=broad-exception-caught  # a damaged head raises anything
        return ""


def _spot(lat: float, lon: float) -> str:
    # Cameras without a signal write 0, 0.
    good = abs(lat) <= 90 and abs(lon) <= 180 and (abs(lat) > 0.001 or abs(lon) > 0.001)
    return f"{lat:.5f},{lon:.5f}" if good else ""


def counts(db: sqlite3.Connection, source: Path | None = None) -> list[str]:
    """How many files of each kind were read, wait, or could not be read, and are in the list. No names."""
    found: dict[str, Counter] = {}
    for path, _ in files_of(source) if source else ():
        found.setdefault(os.path.splitext(path)[1].lower() or "none", Counter())["in the list"] += 1
    for path, state in db.execute("SELECT path, state FROM photo"):
        found.setdefault(os.path.splitext(path)[1].lower() or "none", Counter())[state] += 1
    return [f"{kind}: " + ", ".join(f"{state} {count:,}" for state, count in sorted(states.items()))
            for kind, states in sorted(found.items())]


def read_wholes(db: sqlite3.Connection, model) -> None:
    """First pass: the small picture, its colours, and the vector of the whole.

    Files that could not be read are tried again: there are few, and the fault may have been in this program.
    """
    waiting = db.execute("SELECT id, path FROM photo WHERE state IN ('new', 'damaged') ORDER BY state = 'damaged', id").fetchall()
    progress = _Progress("whole pictures", len(waiting))
    missing = 0
    with ThreadPoolExecutor(_READERS) as readers:
        done = _in_order(readers, small_pictures, waiting)
        for group in _groups(done, _BATCH):
            frames = [(photo, at, jpeg) for (photo, _), found in group if isinstance(found, list)
                      for at, jpeg in enumerate(found)]
            images = [_opened(jpeg) for _, _, jpeg in frames]
            vectors = model.pictures(images) if images else []
            with db:
                for (photo, at, jpeg), vector in zip(frames, vectors):
                    db.execute("INSERT OR REPLACE INTO picture VALUES (?, ?, ?)", (photo, at, jpeg))
                    db.execute("INSERT OR REPLACE INTO trace VALUES (?, ?, 0, ?)", (photo, at, _packed(vector)))
                shares: dict[int, list[np.ndarray]] = {}
                for (photo, _, _), image in zip(frames, images):
                    shares.setdefault(photo, []).append(colour_shares(image))
                for (photo, _), found in group:
                    if isinstance(found, list):
                        missing = 0
                        db.execute(
                            "UPDATE photo SET state = 'whole', colours = ? WHERE id = ?",
                            (np.mean(shares[photo], axis=0).astype(np.float32).tobytes(), photo),
                        )
                    elif found == "damaged":
                        db.execute("UPDATE photo SET state = 'damaged' WHERE id = ?", (photo,))
                    else:
                        missing += 1
            progress.add(len(group), len(frames))
            if missing >= _GONE:
                raise DriveGone
    progress.end()


def read_parts(db: sqlite3.Connection, model) -> None:
    """Second pass: the vectors of the parts, from the small pictures. No original is opened."""
    waiting = [row[0] for row in db.execute("SELECT id FROM photo WHERE state = 'whole' ORDER BY id")]
    progress = _Progress("parts", len(waiting))
    for group in _groups(iter(waiting), max(1, _BATCH // len(PARTS))):
        crops, keys = [], []
        for photo in group:
            for at, jpeg in db.execute("SELECT at, jpeg FROM picture WHERE photo = ?", (photo,)).fetchall():
                image = _opened(jpeg)
                crops += parts_of(image)
                keys += [(photo, at, part) for part in range(1, len(PARTS) + 1)]
        vectors = model.pictures(crops)
        with db:
            db.executemany("INSERT OR REPLACE INTO trace VALUES (?, ?, ?, ?)",
                           [(*key, _packed(vector)) for key, vector in zip(keys, vectors)])
            db.executemany("UPDATE photo SET state = 'all' WHERE id = ?", [(photo,) for photo in group])
        progress.add(len(group), len(crops))
    progress.end()


def read_letters(db: sqlite3.Connection, letters) -> None:
    """The letters in the small pictures. No original is opened."""
    waiting = [row[0] for row in db.execute(
        "SELECT id FROM photo WHERE state IN ('whole', 'all') AND id NOT IN (SELECT photo FROM written) ORDER BY id")]
    progress = _Progress("letters", len(waiting))

    def written(pictures: list[bytes]) -> str:
        lines = [line for jpeg in pictures for line, _ in letters.read(_opened(jpeg))]
        return "\n".join(dict.fromkeys(lines))

    with ThreadPoolExecutor(os.cpu_count() or 1) as readers:
        for group in _groups(iter(waiting), 4 * _BATCH):
            pictures = [[row[0] for row in db.execute("SELECT jpeg FROM picture WHERE photo = ? ORDER BY at", (photo,))]
                        for photo in group]
            with db:
                db.executemany("INSERT OR REPLACE INTO written (photo, text) VALUES (?, ?)", zip(group, readers.map(written, pictures)))
            progress.add(len(group), sum(map(len, pictures)))
    progress.end()


def read_originals(db: sqlite3.Connection, letters, side: int) -> None:
    """The letters in the originals of photos, which small pictures lose. Needs the drive, can be stopped.

    Photos with letters in the small picture come first: they are the likeliest to have more. At the end, or when it is
    stopped, it prints what takes the time and how much the originals add, so one can tell whether the rest is worth it.
    """
    waiting = [row for row in db.execute(
        "SELECT id, path FROM photo JOIN written ON photo = id WHERE original = 0 ORDER BY text = '', id") if not is_video(row[1])]
    progress = _Progress("letters in originals", len(waiting))
    missing, facts = 0, Counter()

    def opened(job: tuple[int, str]) -> tuple[Image.Image | str, float]:
        start = time.perf_counter()
        return original_at(job[1], side), time.perf_counter() - start

    def written(job: tuple[tuple[int, str], tuple[Image.Image | str, float]]) -> tuple[list[str], float]:
        image, start = job[1][0], time.perf_counter()
        lines = [] if isinstance(image, str) else [line for line, _ in letters.read(image, side)]
        return lines, time.perf_counter() - start

    # A drive on the network answers slowly but many at once.
    at_once, cores = default_hash_workers({Path(path).anchor for _, path in waiting}), os.cpu_count() or 1
    try:
        with ThreadPoolExecutor(at_once) as readers, ThreadPoolExecutor(cores) as workers:
            # No photo waits for a group to end: one full of text takes twenty times as long as another.
            for group in _groups(_in_order(workers, written, _in_order(readers, opened, waiting)), _BATCH):
                with db:
                    for ((photo, path), (image, opening)), (lines, reading) in group:
                        missing = missing + 1 if image == "missing" else 0
                        if image == "missing":
                            continue
                        known = db.execute("SELECT text FROM written WHERE photo = ?", (photo,)).fetchone()[0]
                        text = "\n".join(dict.fromkeys([line for line in known.split("\n") if line] + lines))
                        db.execute("UPDATE written SET text = ?, original = 1 WHERE photo = ?", (text, photo))
                        kind = Path(path).suffix.lower()
                        some = "with letters" if known else "without letters"
                        facts.update({"done": 1, "reading": reading, (kind, "files"): 1, (kind, "opening"): opening,
                                      (some, "photos"): 1, (some, "more"): text != known, (some, "added"): len(text) - len(known)})
                progress.add(len(group), len(group))
                if missing >= _GONE:
                    raise DriveGone
    finally:
        progress.end()
        _tell_originals(facts, at_once, cores)


def _tell_originals(facts: Counter, at_once: int, cores: int) -> None:
    """Numbers only: no name, no letters."""
    if not facts["done"]:
        return
    print(f"finding letters: {facts['reading'] / facts['done']:.2f} s a photo, {cores} at once")
    for kind, files in sorted((key[0], count) for key, count in facts.items() if key[1:] == ("files",)):
        print(f"opening {kind}: {facts[kind, 'opening'] / files:.2f} s a photo, {at_once} at once, {files:,} photos")
    for some in ("with letters", "without letters"):
        if photos := facts[some, "photos"]:
            print(f"{some} in the small picture: {photos:,}, the original has more in {facts[some, 'more'] / photos:.0%}, "
                  f"{facts[some, 'added'] / photos:.1f} letters a photo")


def original_at(path: str, side: int) -> Image.Image | str:
    """A photo upright, made smaller to ``side``; else why there is none. A raw one by the picture the camera put in it."""
    if not Path(path).is_file():
        return "missing"
    try:
        inside = _raw_picture(path) if get_file_type(Path(path))[0] == "raw" else None
        # Read in one go: opened by its path, a photo takes dozens of trips to the drive, each a wait on a network.
        with inside or Image.open(io.BytesIO(Path(path).read_bytes())) as image:
            image.draft("RGB", (side, side))  # a JPG is decoded no larger than needed
            turn_upright(image)
            small = with_transparency(image).convert("RGB")
        small.thumbnail((side, side))
        return small
    except Exception:  # pylint: disable=broad-exception-caught  # a damaged file raises anything
        return "damaged"


def _raw_picture(path: str) -> Image.Image | None:
    """The finished picture that a camera keeps in a raw file, turned by its own note; else one made from the raw one.

    LibRaw reads only that part of the file. None for a TIFF that no camera made.
    """
    import rawpy  # pylint: disable=import-outside-toplevel

    try:
        with rawpy.imread(path) as raw:
            try:
                inside = raw.extract_thumb()
                if inside.format == rawpy.ThumbFormat.JPEG:
                    return Image.open(io.BytesIO(inside.data))
            except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
                pass
            return Image.fromarray(raw.postprocess(use_auto_wb=True, output_bps=8, half_size=True))
    except rawpy.LibRawError:
        return None


def letters_by_size(db: sqlite3.Connection, letters, most: int = 200) -> dict[str, int]:
    """How many letters are read in the small pictures and in the originals of the same few photos.

    Tells whether it is worth to open all originals for it. Numbers only.
    """
    photos = [row for row in db.execute("SELECT id, path FROM photo WHERE state IN ('whole', 'all') ORDER BY id")
              if not is_video(row[1])][:most]
    found = Counter()

    def count(job: tuple[int, str], jpeg: bytes) -> Counter | None:
        original = original_at(job[1], 1920)
        if isinstance(original, str):
            return None
        sizes = {"small picture": (_opened(jpeg), 960), "original at 960": (original, 960), "original at 1920": (original, 1920)}
        return Counter({"photos": 1} | {name: sum(len(line) for line, _ in letters.read(*size)) for name, size in sizes.items()})

    jobs = [(job, db.execute("SELECT jpeg FROM picture WHERE photo = ? AND at = 0", job[:1]).fetchone()[0]) for job in photos]
    with ThreadPoolExecutor(os.cpu_count() or 1) as readers:
        for one in readers.map(lambda job: count(*job), jobs):
            found += one or Counter()
    return dict(found)


def small_pictures(job: tuple[int, str]) -> list[bytes] | str:
    """The small picture of a photo, or some moments of a video; else why there is none."""
    path = Path(job[1])
    if is_video(job[1]):
        return _moments_of(path)
    record = FileRecord(path, "trial", get_file_type(path)[0])
    _, record, data = read_for_record(0, record)
    if isinstance(data, ReadFailure):
        return "missing"
    if data is not None:
        # The scan's own way to the small picture; it contains every damage by itself.
        thumb = getattr(compute_from_bytes(0, record, data)[1], "thumb", None)
        if thumb is not None:
            return [thumb.bytes()]
    try:
        with Image.open(path if data is None else io.BytesIO(data)) as image:
            turn_upright(image)
            return [thumbnail_from_image(with_transparency(image))]
    except Exception:  # pylint: disable=broad-exception-caught  # a damaged file raises anything
        return "damaged"


def _moments_of(path: Path) -> list[bytes] | str:
    ffmpeg, ffprobe = _resolve_media_tool("ffmpeg"), _resolve_media_tool("ffprobe")
    if ffmpeg is None or not path.is_file():
        return "missing"
    length = 0.0
    if ffprobe is not None:
        try:
            length = float(_run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                                 "-of", "csv=p=0", str(path)]))
        except ValueError:
            pass
    side = f"scale={THUMBNAIL_SIDE}:{THUMBNAIL_SIDE}:force_original_aspect_ratio=decrease"
    # The first picture stream is the video. Left alone, ffmpeg takes the largest, which in a motion photo is one still.
    frames = [
        _run([ffmpeg, "-v", "error", "-ss", f"{length * moment:.2f}", "-i", str(path), "-map", "0:v:0", "-frames:v", "1",
              "-vf", side, "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "-"])
        for moment in (_MOMENTS if length else (0,))
    ]
    return [frame for frame in frames if frame] or "damaged"


def _run(command: list[str]) -> bytes:
    try:
        return subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=_TOOL_SECONDS,
                              check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return b""


def parts_of(image: Image.Image) -> list[Image.Image]:
    width, height = image.size
    return [
        image.crop((round(x * width), round(y * height),
                    max(1, round((x + PART_SIDE) * width)), max(1, round((y + PART_SIDE) * height))))
        for x, y in PARTS
    ]


def colour_shares(image: Image.Image) -> np.ndarray:
    """How much of the picture has each of :data:`COLOURS`, as shares that add up to one."""
    hsv = np.asarray(image.convert("RGB").resize((64, 64), Image.Resampling.BOX).convert("HSV"), np.float32)
    hue, strength, light = hsv[..., 0] * 360 / 255, hsv[..., 1] / 255, hsv[..., 2] / 255
    names = np.select(
        [light < 0.2, (strength < 0.15) & (light > 0.8), strength < 0.15,
         ((hue < 45) | (hue >= 345)) & (light < 0.65) & (hue >= 12) & (hue < 345),
         ((hue >= 330) | (hue < 12)) & (strength < 0.5) & (light > 0.6),
         (hue < 12) | (hue >= 345), hue < 45, hue < 70, hue < 160, hue < 195, hue < 255, hue < 290],
        [9, 11, 10, 8, 7, 0, 1, 2, 3, 4, 5, 6], 7)
    return np.bincount(names.ravel(), minlength=len(COLOURS)) / names.size


def _opened(jpeg: bytes) -> Image.Image:
    return Image.open(io.BytesIO(jpeg)).convert("RGB")


def _packed(vector: np.ndarray) -> bytes:
    return vector.astype(np.float16).tobytes()


def _in_order(readers: ThreadPoolExecutor, work, jobs: Iterable) -> Iterator:
    """``(job, result)`` in order, with only a few results waiting in memory."""
    ahead: deque = deque()
    for job in jobs:
        ahead.append((job, readers.submit(work, job)))
        if len(ahead) > 2 * _BATCH:
            first, result = ahead.popleft()
            yield first, result.result()
    while ahead:
        first, result = ahead.popleft()
        yield first, result.result()


def _groups(items: Iterable, size: int) -> Iterator[list]:
    group = []
    for item in items:
        group.append(item)
        if len(group) == size:
            yield group
            group = []
    if group:
        yield group


class _Progress:
    def __init__(self, title: str, total: int) -> None:
        self._title, self._total = title, total
        self._start = self._told = time.monotonic()
        self._files = self._traces = 0

    def add(self, files: int, traces: int) -> None:
        self._files += files
        self._traces += traces
        if time.monotonic() - self._told > 15:
            self._told = time.monotonic()
            self._tell()

    def _tell(self) -> None:
        seconds = time.monotonic() - self._start
        left = (self._total - self._files) * seconds / max(1, self._files) / 60
        print(f"{self._title}: {self._files:,} of {self._total:,}, "
              f"{self._traces / max(seconds, 0.01):.1f} traces a second, {left:.0f} minutes left", flush=True)

    def end(self) -> None:
        if self._files:
            self._tell()
