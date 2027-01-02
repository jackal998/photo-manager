"""A scan does not read a file again that has not changed (R-SCAN-26): whole scans.

What can go wrong for the user: a file that did change and is judged by what it was, so that
the only copy of something is offered for delete; a list that differs from the one a full
scan makes; and a scan that a damaged or full disk stops.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import errno
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import threading
import time

from PIL import Image
import pytest

from core.app_service import known_files, same_pixels_pass, small_copy_pass
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.scan_runner import run_pipeline
from infrastructure import read_files
from infrastructure.image_service import ImageService
from infrastructure.read_files import ReadFile, ReadFiles
from qa.web._small_copy import write_same_pixels, write_small_copy
from scanner import dedup, hasher, media, walker
from scanner.exif import ExiftoolProcess
from scanner.file_stamp import FileStamp, stamp_of
from scanner.thumb_store import ThumbStore
from scanner.walker import FileRecord
from tests.test_cleaning import CID, _clip, _live_photo
from tests.test_scan_runner import _SpyBus

SANDBOX = Path(__file__).parents[1] / "qa" / "sandbox"


@pytest.fixture(autouse=True)
def app_data(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setattr(hasher, "_SETTLED_NS", 0)  # the photos here were made just now
    return tmp_path / "app"


@pytest.fixture(autouse=True)
def _some_exiftool(monkeypatch):
    """What exiftool did not answer for is read again on purpose. Where it is not installed, as
    on the Windows machine of the checks, somebody has to answer, or no HEIC is ever known."""
    if shutil.which("exiftool") is None:
        monkeypatch.setattr(ExiftoolProcess, "__init__", lambda _: None)
        monkeypatch.setattr(ExiftoolProcess, "close", lambda _: None)
        monkeypatch.setattr(ExiftoolProcess, "kill", lambda _: None)
        monkeypatch.setattr(ExiftoolProcess, "execute", lambda _, args, **__: json.dumps(
            [{"SourceFile": str(arg)} for arg in args if os.path.isabs(str(arg))]
        ))


@pytest.fixture
def read(monkeypatch) -> list[str]:
    """The names of the files that the scan opened to learn what is in them."""
    names: list[str] = []
    real = hasher._stamped

    def noted(record, handle):
        names.append(record.path.name)
        return real(record, handle)

    monkeypatch.setattr(hasher, "_stamped", noted)
    return names


@pytest.fixture
def typed(monkeypatch) -> list[str]:
    """The names of the files that were opened to learn their type."""
    names: list[str] = []
    real = media._magic_type

    def noted(path):
        names.append(path.name)
        return real(path)

    monkeypatch.setattr(media, "_magic_type", noted)
    return names


def _photo(path: Path, seed: int, *, second: int | None = 0, quality: int = 92, **options) -> Path:
    cells = Image.frombytes("RGB", (12, 9), random.Random(seed).randbytes(12 * 9 * 3))
    exif = Image.Exif()
    if second is not None:
        exif[0x8769] = {0x9003: datetime(2024, 5, 5, 10, 0, second).strftime("%Y:%m:%d %H:%M:%S")}
        exif[0x010F], exif[0x0110] = "maker", "phone"
    cells.resize((800, 600), Image.Resampling.BICUBIC).save(path, quality=quality, exif=exif, **options)
    return path


@pytest.fixture
def library(tmp_path) -> Path:
    """Every kind of file, copies of several kinds, and files that no scan can read."""
    folder = tmp_path / "library"
    folder.mkdir()
    for name in ("formats", "format-dup", "live-photo", "videos", "exif-edge", "corrupted"):
        shutil.copytree(SANDBOX / name, folder / name)
    _photo(folder / "one.jpg", 1)
    _photo(folder / "one again.jpg", 1, quality=70)
    shutil.copy(folder / "one.jpg", folder / "one copy.jpg")
    _photo(folder / "one small.jpg", 1, second=None, quality=60)
    _photo(folder / "two.png", 2)
    _photo(folder / "a jpeg.jpg", 4).rename(folder / "a jpeg.heic")
    _photo(folder / "a jpeg again.jpg", 4, quality=70)
    _photo(folder / "alone.jpg", 3, second=30)
    return folder


def _burst(folder: Path) -> None:
    """One view, and the camera moves on: two shots fit, and the first and the last do not."""
    wide = Image.frombytes("RGB", (24, 9), random.Random(40).randbytes(24 * 9 * 3)).resize((1600, 600), Image.Resampling.BICUBIC)
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "maker", "phone"
    for number in range(4):
        exif[0x8769] = {0x9003: f"2024:05:06 10:00:0{number + 1}"}
        wide.crop((number * 110, 0, number * 110 + 800, 600)).save(folder / f"burst {number}.jpg", quality=92, exif=exif)


def _scan(library: Path, *, memory: bool = True, bus: _SpyBus | None = None, **config) -> tuple[dict, list[str]]:
    """All that the scan wrote into the list, and its log."""
    out, bus = library.parent / "list.sqlite", bus or _SpyBus()
    out.unlink(missing_ok=True)
    run_pipeline(
        ScanConfig(sources={"src": library}, output_path=out, auto_select_enabled=True,
                   auto_select_aggressive_delete=True, **config),
        _CancelToken(), bus, known_files=ReadFiles("this version") if memory else None,
    )
    assert bus.finished_paths, bus.failed_msgs
    return _written(out), bus.logs


def _written(path: Path) -> dict[str, list]:
    with closing(sqlite3.connect(path)) as conn:
        tables = [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        found = {name: sorted(conn.execute(f"SELECT * FROM {name}").fetchall(), key=repr) for name in tables}
    found["list_settings"] = [row for row in found["list_settings"] if row[0] != "scanned"]  # when it was
    found.pop("decision_log", None)
    found.pop("unread_files", None)  # tests/test_read_again.py
    return found


def test_a_second_scan_reads_nothing_and_writes_the_same_list(library, read):
    full, _ = _scan(library, memory=False)
    first, _ = _scan(library)
    everything = sorted(read[: len(read) // 2])
    read.clear()

    second, log = _scan(library)

    assert first == full
    assert second == full
    assert any(row[-1] is not None for row in full["migration_manifest"]), "nothing to compare"
    # Only what no scan can read is tried again.
    assert set(read) <= {"corrupted_truncated.jpg", "corrupted_garbage.jpg", "corrupted_empty.jpg"}
    assert len(everything) > 20
    assert any("have not changed since they were last read" in line for line in log)


def test_an_unchanged_file_is_not_opened_for_its_type(library, typed):
    first, _ = _scan(library)
    assert {"a jpeg.heic", "two.png"} <= set(typed)
    typed.clear()
    _photo(library / "new.jpg", 5).rename(library / "new.heic")

    second, _ = _scan(library)

    assert typed == ["new.heic"]
    assert second == _scan(library, memory=False)[0] != first


def test_a_type_that_could_not_be_seen_for_a_moment_is_looked_up_again(library, monkeypatch):
    """Kept as what the ending says, a JPEG named ``.heic`` would stay a HEIC for good."""
    real, away = media._magic_type, []

    def busy(path):
        away.append(path.name)
        raise PermissionError(errno.EACCES, "in use")

    monkeypatch.setattr(media, "_magic_type", busy)
    _scan(library)
    assert "a jpeg.heic" in away
    monkeypatch.setattr(media, "_magic_type", real)

    assert _scan(library)[0] == _scan(library, memory=False)[0]


@pytest.mark.parametrize("ending", ["heic", "gif"])
def test_a_file_that_came_after_its_type_was_seen_gets_the_right_one_next_time(library, monkeypatch, ending):
    """A program copies it into the folder during the scan: there is room for it, and nothing
    in it yet. Kept, the type would be wrong for good, and with it which file is kept."""
    (library / f"late.{ending}").write_bytes(bytes(9999))
    real = walker.with_types

    def and_then_it_is_there(records, cancelled):
        typed = real(records, cancelled)
        shutil.copy(library / "one.jpg", library / f"late.{ending}")
        return typed

    monkeypatch.setattr(walker, "with_types", and_then_it_is_there)
    _scan(library)
    monkeypatch.setattr(walker, "with_types", real)

    assert _scan(library)[0] == _scan(library, memory=False)[0]


def test_a_photo_is_not_read_for_the_number_of_its_clip(tmp_path, read, monkeypatch):
    """A video has no number. The second scan opened the photo of every Live Photo for it: three
    minutes in a library where nothing had changed."""
    monkeypatch.setattr(ExiftoolProcess, "execute", lambda _, args, **__: json.dumps(
        [{"SourceFile": str(args[-1]), "QuickTime:ContentIdentifier": CID}]
    ))
    folder = tmp_path / "library"
    folder.mkdir()
    for trip in ("trip", "trip copy"):
        _live_photo(folder / trip, _clip())
    _scan(folder)
    read.clear()

    found, _ = _scan(folder)

    assert len(found["migration_manifest"]) == 4
    with closing(sqlite3.connect(tmp_path / "list.sqlite")) as conn:
        groups = conn.execute("SELECT COUNT(DISTINCT group_id), COUNT(group_id) FROM migration_manifest").fetchone()
    assert groups == (1, 4), "they are no group: nothing is tested"
    assert read == []


@pytest.fixture
def compared(monkeypatch) -> list[str]:
    """The names of the copies that were compared in full detail."""
    names: list[str] = []

    def note(module, question):
        real = getattr(module, question)

        def noted(kept, copy):
            names.append(copy.name)
            return real(kept, copy)

        monkeypatch.setattr(module, question, noted)

    note(small_copy_pass, "is_reduced_copy")
    note(same_pixels_pass, "show_the_same")
    return names


@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize("write, copy", [(write_small_copy, "b_sent.jpg"), (write_same_pixels, "b_saved.jpg")])
def test_a_copy_is_compared_in_full_detail_once(library, compared, write, copy, changed):
    """Two minutes for 270 smaller ones, in every scan of a library where nothing had changed."""
    write(library, changed=changed)
    full, _ = _scan(library, memory=False)
    _scan(library)
    assert compared.count(copy) == 2, "nothing to compare: nothing is tested"
    compared.clear()

    second, log = _scan(library)

    assert (second, compared) == (full, [])
    assert not any(line.startswith("Comparing") for line in log), "it says that it reads them"
    assert _scan(library, read_every_file=True)[0] == full
    assert copy in compared


def test_two_pictures_are_laid_over_each_other_once(library, monkeypatch):
    """Half of the time for grouping 40,000 files, in every scan."""
    import scanner.camera_moved as moved

    _burst(library)
    asked, compare = [], moved._best
    monkeypatch.setattr(moved, "_best", lambda a, b: asked.append(1) or compare(a, b))
    full, _ = _scan(library, memory=False)
    _scan(library)
    assert asked, "nothing to compare: nothing is tested"
    asked.clear()

    assert (_scan(library)[0], asked) == (full, [])
    assert _scan(library, read_every_file=True)[0] == full
    assert asked


@pytest.mark.parametrize("trouble", [
    OSError(errno.EIO, "Input/output error"), MemoryError(), RuntimeError("Out of memory"),
    ValueError("Decoder plugin generated an error: out of memory"),
], ids=["drive", "memory", "memory of the HEIC decoder", "memory of its plugin"])
def test_a_smaller_copy_that_cannot_be_read_for_a_moment_is_compared_again(library, compared, monkeypatch, trouble):
    write_small_copy(library)
    full, _ = _scan(library, memory=False)

    def away(path):
        raise trouble

    with monkeypatch.context() as broken:
        broken.setattr("scanner.small_copy._check_kept", away)
        assert _scan(library)[0] != full, "nothing is lost by it: nothing is tested"
    assert _scan(library)[0] == full


@pytest.mark.parametrize("write, name", [
    (write_same_pixels, "a_photo.jpg"), (write_same_pixels, "b_saved.jpg"),
    (write_small_copy, "a_photo.jpg"), (write_small_copy, "b_sent.jpg"),
])
def test_a_copy_that_is_saved_again_during_the_scan_is_compared_anew(library, compared, monkeypatch, write, name):
    """The answer of the scan before is about what the file was. Keep best would mark a photo
    that shows something else by now."""
    copy = write(library)[1].name
    _scan(library)
    assert copy in compared
    compared.clear()
    real = dedup.classify

    def save_first(*args, **options):
        _photo(library / name, 9)
        return real(*args, **options)

    monkeypatch.setattr(dedup, "classify", save_first)
    _scan(library)
    assert compared == [copy]


def test_the_same_picture_that_cannot_be_read_for_a_moment_is_compared_again(library, monkeypatch):
    write_same_pixels(library)
    full, _ = _scan(library, memory=False)
    with monkeypatch.context() as broken:
        broken.setattr("scanner.same_pixels.beside_the_jpeg", lambda *_: 1 / 0)
        assert _scan(library)[0] != full, "nothing is lost by it: nothing is tested"
    assert _scan(library)[0] == full


def _with_its_old_date(path: Path, change) -> None:
    seen = path.stat()
    change(path)
    os.utime(path, ns=(seen.st_atime_ns, seen.st_mtime_ns))
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (seen.st_size, seen.st_mtime_ns)


def _one_byte(path: Path) -> None:
    with path.open("r+b") as handle:
        handle.seek(-100, os.SEEK_END)
        old = handle.read(1)
        handle.seek(-1, os.SEEK_CUR)
        handle.write(bytes([old[0] ^ 1]))


def _swap(library: Path) -> None:
    one, other = library / "alone.jpg", library / "two.png"
    one.rename(library / "x")
    other.rename(one)
    (library / "x").rename(other)


@pytest.mark.parametrize("change, expected", [
    (lambda folder: _with_its_old_date(folder / "one copy.jpg", _one_byte), {"one copy.jpg"}),
    (lambda folder: _photo(folder / "one.jpg", 9), {"one.jpg"}),
    (lambda folder: _photo(folder / "alone again.jpg", 3, second=30, quality=70), {"alone again.jpg"}),
    (lambda folder: (folder / "one.jpg").unlink(), set()),
    (_swap, {"alone.jpg", "two.png"}),
], ids=["same size and date", "edited", "a copy came", "one went", "two names swapped"])
def test_what_changed_is_read_and_the_list_is_that_of_a_full_scan(library, read, change, expected):
    _scan(library)
    time.sleep(0.02)  # the clock of the file system goes in steps
    change(library)
    read.clear()
    known, _ = _scan(library)
    now_read = {name for name in read if not name.startswith("corrupted")}

    full, _ = _scan(library, memory=False)

    assert known == full
    assert _scan(library)[0] == full, "what was kept of the changed files is wrong"
    assert expected <= now_read
    # A changed file is compared with its group, whose pictures are wanted then. No others.
    assert not now_read & {"scene_a.heic", "scene_a.jpg", "fmt_heic.heic", "subsecond.jpg", "IMG_0001.MOV"}


def test_a_file_without_a_time_of_its_last_change_is_always_read(library, read, monkeypatch):
    """A USB stick has no such time: an edit that keeps size and date would go unseen."""
    monkeypatch.setattr(hasher, "stamp_of_open", lambda fd: None)
    monkeypatch.setattr(known_files, "stamp_of", lambda path: None)
    _scan(library)
    read.clear()
    _scan(library)
    assert "one.jpg" in read


def test_a_file_that_changed_right_before_it_was_read_is_read_again(library, read, monkeypatch):
    monkeypatch.setattr(hasher, "_SETTLED_NS", 10**12)
    _scan(library)
    read.clear()
    _scan(library)
    assert "one.jpg" in read


def test_the_user_can_have_every_file_read(library, read):
    _scan(library, read_every_file=True)  # the very first one, and it is remembered
    read.clear()
    _scan(library)
    assert "one.jpg" not in read
    _scan(library, read_every_file=True)
    assert "one.jpg" in read


def test_a_stopped_scan_goes_on_where_it_was(library, read, monkeypatch):
    monkeypatch.setattr(known_files, "_SAVE_EVERY", 1)
    token, read_first = _CancelToken(), []

    class _StopsSoon(_SpyBus):
        def stage(self, stage_name, completed, total, files_per_sec):
            if stage_name == "HASH" and completed >= 12:
                token.request()

    bus = _StopsSoon()
    monkeypatch.setattr("core.app_service.scan_runner._STAGE_EMIT_INTERVAL_SECONDS", 0)
    run_pipeline(ScanConfig(sources={"src": library}, output_path=library.parent / "x.sqlite", workers=1),
                 token, bus, known_files=ReadFiles("this version"))
    assert bus.failed_msgs == ["Scan cancelled."]
    read_first += read
    read.clear()

    known, _ = _scan(library)

    assert set(read_first) - set(read), "nothing was kept of the stopped scan"
    assert known == _scan(library, memory=False)[0]


def _says_nothing(*_, **__):
    raise OSError("gone")


def _says_that_it_failed(_, args, **__):
    """What exiftool 12 answers when a file opens and cannot be read."""
    return json.dumps([{"SourceFile": str(args[-1]), "ExifTool:Error": "Input/output error"}])


@pytest.mark.parametrize("answer", [_says_nothing, _says_that_it_failed])
def test_what_exiftool_could_not_read_is_asked_again(library, read, monkeypatch, answer):
    """A date that is missing for one bad moment must not be missing for good."""
    with monkeypatch.context() as broken:
        broken.setattr(ExiftoolProcess, "execute", answer)
        _scan(library)
    read.clear()
    known, _ = _scan(library)
    assert "scene_a.heic" in read and "subsecond.jpg" not in read
    assert known == _scan(library, memory=False)[0]


def test_a_raw_whose_decoder_failed_once_is_read_again(library, monkeypatch):
    """Without memory for one moment, it would have no picture for good and no copies either."""
    (library / "shot.dng").write_bytes(b"what a camera wrote")
    with Image.open(library / "one.jpg") as opened:
        image = opened.convert("RGB")

    def decoded(source):
        if isinstance(source, str) or not source.getvalue().startswith(b"what a camera"):
            return (None,) * 5
        return image.copy(), 800, 600, hasher._grey_signature(image), hasher.thumbnail_from_image(image.copy())

    monkeypatch.setattr(hasher, "_raw_preview_and_sizes", lambda _source: (None,) * 5)
    monkeypatch.setattr(known_files, "is_no_raw", lambda path: path.suffix == ".tif")
    _scan(library)
    monkeypatch.setattr(hasher, "_raw_preview_and_sizes", decoded)
    assert _scan(library)[0] == _scan(library, memory=False)[0]


@pytest.mark.parametrize("what", FileStamp._fields)
def test_each_part_of_the_stamp_counts(library, read, monkeypatch, what):
    """On a NAS that gives the date as the time of the last change, the number is all that
    tells of another file with the old name, size and date."""
    _scan(library)
    monkeypatch.setattr(known_files, "stamp_of", lambda path: stamp_of(path)._replace(**{what: 1}))
    read.clear()
    _scan(library)
    assert "one.jpg" in read


def test_what_is_known_is_taken_over_while_a_slow_server_still_answers(library, read, monkeypatch):
    """Real cost: with 27,000 files on a NAS, one after the other is about twice as long."""
    _scan(library)
    taken, all_seen = threading.Event(), []
    real = known_files._taken_over

    def noted(*args):
        taken.set()
        return real(*args)

    def slow(path):
        if path.name == "two.png":  # the last one
            all_seen.append(taken.wait(20))
        return stamp_of(path)

    monkeypatch.setattr(known_files, "_taken_over", noted)
    monkeypatch.setattr(known_files, "stamp_of", slow)
    read.clear()

    _scan(library)

    assert all_seen == [True]
    assert "one.jpg" not in read


def test_the_drive_is_asked_for_many_files_at_a_time_also_in_a_small_library(library, monkeypatch):
    """A network drive that takes a tenth of a second for each: 5 s for 50 files, not 1 s."""
    _scan(library)
    many = threading.Barrier(4, timeout=20)

    def slow(path):
        if path.name in ("one.jpg", "one copy.jpg", "alone.jpg", "two.png"):
            many.wait()  # raises when the four are not under way at the same time
        return stamp_of(path)

    monkeypatch.setattr(known_files, "stamp_of", slow)
    assert _scan(library)[0]["migration_manifest"]


def test_a_memory_that_is_in_use_for_a_moment_is_used_again(library, read, monkeypatch):
    monkeypatch.setattr(known_files, "_SAVE_EVERY", 4)
    real, tries = ReadFiles.keep, []

    def keep(self, files):
        tries.append(None)
        return len(tries) > 1 and real(self, files)

    monkeypatch.setattr(ReadFiles, "keep", keep)
    _scan(library)
    first = set(read)
    read.clear()
    _scan(library)
    assert len(first - set(read)) > 10


def test_a_photo_that_changed_during_the_scan_gives_no_picture(library):
    """Its number would be about another photo."""
    record = FileRecord(path=library / "one.jpg", source_label="src", file_type="jpeg")
    with pytest.raises(ValueError, match="changed"):
        known_files.PictureLater(record, "0" * 64, ThumbStore()).bytes()


@pytest.mark.parametrize("sql", [
    "UPDATE files SET facts = replace(facts, '2024-05-05', '2014-05-05')",
    "UPDATE files SET extract = '\"x\"'",
    "UPDATE pictures SET grey128 = zeroblob(16384)",
    "UPDATE similarity SET number = 7",
    "UPDATE scenes SET number = 0",
], ids=["a date", "no extract", "a picture", "a number", "how well two fit"])
def test_a_value_that_the_disk_changed_is_not_believed(library, app_data, sql):
    """It is a value like any other: nothing else in the app could notice."""
    _burst(library)
    full, _ = _scan(library)
    with closing(sqlite3.connect(app_data / "read_files.sqlite")) as conn, conn:
        assert conn.execute(sql).rowcount > 0
    assert _scan(library)[0] == full


def test_a_number_is_only_for_a_file_with_a_picture(library):
    """It is remembered by the bytes, and a photo can lie elsewhere with the name of a video."""
    shutil.copy(library / "one again.jpg", library / "one again.mov")
    _scan(library)
    assert _scan(library)[0] == _scan(library, memory=False)[0]


def _garbage(path: Path) -> None:
    path.write_bytes(b"no database" * 5000)


def _torn(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[8192:] = os.urandom(len(data) - 8192)
    path.write_bytes(bytes(data))


@pytest.mark.parametrize("damage", [_garbage, _torn])
def test_a_damaged_memory_costs_time_and_nothing_else(library, read, app_data, damage):
    full, _ = _scan(library)
    damage(app_data / "read_files.sqlite")

    assert _scan(library)[0] == full
    assert _scan(library)[0] == full
    read.clear()
    assert _scan(library)[0] == full
    assert "one.jpg" not in read, "it never recovers"


def test_another_version_reads_everything(library, read):
    _scan(library)
    read.clear()
    run_pipeline(ScanConfig(sources={"src": library}, output_path=library.parent / "x.sqlite"),
                 _CancelToken(), _SpyBus(), known_files=ReadFiles("the next version"))
    assert "one.jpg" in read


def test_a_full_disk_is_left_alone(library, app_data, monkeypatch):
    monkeypatch.setattr(read_files, "_ROOM_LEFT", 10**18)
    full, _ = _scan(library)
    assert full["migration_manifest"]
    memory = app_data / "read_files.sqlite"
    assert not memory.exists() or memory.stat().st_size < 100_000


def test_files_that_no_scan_asks_for_are_forgotten(library, app_data, monkeypatch):
    _burst(library)
    _scan(library)
    (library / "alone.jpg").unlink()
    (library / "burst 3.jpg").unlink()

    def compared() -> int:
        with closing(sqlite3.connect(app_data / "read_files.sqlite")) as conn:
            return conn.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]

    before = compared()
    real = read_files._today()
    monkeypatch.setattr(read_files, "_today", lambda: real + 60)
    _scan(library)
    monkeypatch.setattr(read_files, "_today", lambda: real + 100)
    _scan(library)
    with closing(sqlite3.connect(app_data / "read_files.sqlite")) as conn:
        names = {Path(path).name for (path,) in conn.execute("SELECT path FROM files")}
        counts = {conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone() for t in ("files", "pictures", "used")}
    assert "one.jpg" in names and "alone.jpg" not in names
    assert 0 < compared() < before
    assert len(counts) == 1


def test_the_room_of_what_is_forgotten_is_given_back(app_data, monkeypatch):
    memory, real = ReadFiles("recipe"), read_files._today()
    photos = [
        ReadFile(f"{number}.jpg", "stamp", "jpeg", "{}", "{}", os.urandom(3 * 32 * 32), os.urandom(128 * 128))
        for number in range(40)
    ]
    assert memory.keep(photos)

    def pages() -> int:
        with closing(sqlite3.connect(app_data / "read_files.sqlite")) as conn:
            return conn.execute("PRAGMA page_count").fetchone()[0]

    full = pages()
    in_use = [(one.path, one.stamp) for one in photos[:2]]
    monkeypatch.setattr(read_files, "_today", lambda: real + 60)
    assert list(memory.find(in_use)) == photos[:2]
    assert pages() == full
    monkeypatch.setattr(read_files, "_today", lambda: real + 100)
    assert list(memory.find(in_use)) == photos[:2]
    assert pages() < full / 4


def test_pictures_that_the_review_threw_away_are_not_made_from_all_photos(library, read, tmp_path):
    """After weeks without use the small pictures go. Making them here would read the
    photos one after the other."""
    service = ImageService({"thumbnail_disk_cache_dir": str(tmp_path / "cache")})

    def scan() -> None:
        run_pipeline(ScanConfig(sources={"src": library}, output_path=tmp_path / "x.sqlite"),
                     _CancelToken(), _SpyBus(), service.thumbnail_keeper(), known_files=ReadFiles("this version"))

    scan()
    pictures = list((tmp_path / "cache").rglob("*.jpg"))
    assert pictures
    for picture in pictures:
        picture.unlink()
    read.clear()
    scan()
    assert "one.jpg" not in read


def test_the_stamp_is_the_same_for_an_open_file(library):
    path = library / "one.jpg"
    with path.open("rb") as handle:
        assert hasher.stamp_of_open(handle.fileno()) == stamp_of(path)
