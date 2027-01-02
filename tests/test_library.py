"""The library: a photo keeps its number and its names whatever happens to the file, and nothing
that a person said is lost. Made-up photos, and whole scans of them."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta
import hashlib
import os
from pathlib import Path
import random
import shutil
import sqlite3
import sys
import threading

from PIL import Image
import pytest

from core.app_service import library_fill
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.library_fill import FillLibrary
from core.app_service.scan_runner import run_pipeline
from infrastructure import library as library_file
from infrastructure.library import VERSION, Library, NewerLibrary, SeenFile
from scanner import hasher
from tests.test_cleaning import CID, _clip, _live_photo
from tests.test_scan_runner import _SpyBus

SANDBOX = Path(__file__).parents[1] / "qa" / "sandbox"


@pytest.fixture(autouse=True)
def _app_data(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setattr(hasher, "_SETTLED_NS", 0)


@pytest.fixture
def photos(tmp_path) -> Path:
    folder = tmp_path / "photos"
    (folder / "trip").mkdir(parents=True)
    _photo(folder / "one.jpg", 1)
    _photo(folder / "trip" / "two.jpg", 2, second=2)
    return folder


def _photo(path: Path, seed: int, *, second: int | None = 1, rating: int = 0, place=None, quality=92) -> Path:
    exif = Image.Exif()
    if second is not None:
        exif[0x8769] = {0x9003: f"2024:05:05 10:00:{second:02}"}
    if rating:
        exif[0x4746] = rating
    if place:
        exif[0x8825] = {1: "N", 2: (place[0], 0, 0), 3: "E", 4: (place[1], 0, 0)}
    cells = Image.frombytes("RGB", (12, 9), random.Random(seed).randbytes(12 * 9 * 3))
    cells.resize((400, 300), Image.Resampling.BICUBIC).save(path, quality=quality, exif=exif)
    return path


def _scan(*folders: Path) -> Library:
    bus = _SpyBus()
    sources = {str(number): folder for number, folder in enumerate(folders)}
    run_pipeline(ScanConfig(sources=sources, output_path=folders[0].parent / "list.sqlite", workers=1),
                 _CancelToken(), bus, keep_facts=FillLibrary(sources.values()))
    assert bus.finished_paths, bus.failed_msgs
    return Library()


def _link(place: Path, folder: Path) -> None:
    """A junction on Windows: an ordinary user may make one, and it is what people have there."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(folder), str(place))
    else:
        place.symlink_to(folder, target_is_directory=True)


def _clock_in(year: int) -> type[datetime]:
    class Ahead(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz).replace(year=year)

    return Ahead


def _rows(library: Library, sql: str) -> list[tuple]:
    with closing(sqlite3.connect(library.path)) as db:
        return db.execute(sql).fetchall()


def _numbers(library: Library) -> dict[str, int]:
    """The photo of each file that is there, by the name of the file."""
    return {Path(path).name: photo for path, photo in _rows(library, "SELECT path, photo FROM file")}


def _shown(library: Library) -> set[int]:
    return {photo for photo, in _rows(library, "SELECT id FROM photo WHERE is_here = 1")}


# --- One picture, one number ---------------------------------------------------------------


def test_copies_are_one_photo_and_a_picture_that_only_looks_alike_is_another(photos):
    shutil.copy(photos / "one.jpg", photos / "one copy.jpg")
    _photo(photos / "one rated.jpg", 1, rating=5)
    _photo(photos / "one again.jpg", 1, quality=60)

    numbers = _numbers(_scan(photos))

    assert numbers["one.jpg"] == numbers["one copy.jpg"] == numbers["one rated.jpg"]
    assert len({numbers["one.jpg"], numbers["one again.jpg"], numbers["two.jpg"]}) == 3


def test_a_moved_renamed_and_rated_photo_keeps_its_number_and_its_names(photos):
    first = _scan(photos)
    number = _numbers(first)["one.jpg"]
    first.say([number], "Mochi")
    (photos / "one.jpg").unlink()
    _photo(photos / "trip" / "cat.jpg", 1, rating=5)  # the same picture, other bytes

    library = _scan(photos)

    assert _numbers(library) == {"cat.jpg": number, "two.jpg": _numbers(first)["two.jpg"]}
    assert library.labels(number) == ["Mochi"]


def test_an_edited_photo_keeps_its_number_unless_the_old_picture_is_still_there(photos):
    shutil.copy(photos / "trip" / "two.jpg", photos / "two before.jpg")
    before = _numbers(_scan(photos))
    _photo(photos / "one.jpg", 7)
    _photo(photos / "trip" / "two.jpg", 8, second=2)

    after = _numbers(_scan(photos))

    assert after["one.jpg"] == before["one.jpg"]
    assert after["two before.jpg"] == before["two.jpg"]
    assert after["two.jpg"] not in before.values()


def test_another_photo_under_an_old_name_is_a_new_one(photos):
    before = _numbers(_scan(photos))
    _photo(photos / "one.jpg", 7, second=40)

    after = _numbers(_scan(photos))

    assert after["one.jpg"] not in before.values()


def test_the_old_picture_coming_back_beside_the_edited_one_is_a_photo_of_its_own(photos):
    shutil.copy(photos / "one.jpg", photos.parent / "kept.jpg")
    before = _numbers(_scan(photos))
    _photo(photos / "one.jpg", 7)
    _scan(photos)
    shutil.move(photos.parent / "kept.jpg", photos / "kept.jpg")

    after = _numbers(_scan(photos))

    assert after["one.jpg"] == before["one.jpg"]
    assert after["kept.jpg"] not in before.values()


def _seen(path: str, sha256: str, picture: str | None, taken: str | None = "2024-05-05T10:00:00") -> SeenFile:
    return SeenFile(path, 1, 1, sha256, picture, "photo", taken)


def test_a_version_that_takes_other_fingerprints_tears_no_photo_apart(tmp_path):
    """The copy in a folder that is not scanned this time still has the fingerprint of the old version."""
    library = Library()
    library.keep([_seen("a/one", "s1", "old"), _seen("b/one", "s2", "old")])

    library.keep([_seen("a/one", "s1", "new")._replace(recipe="2")])

    assert len(set(_numbers(library).values())) == 1
    assert len(_rows(library, "SELECT id FROM photo")) == 1


def test_two_photos_that_turn_out_to_be_one_picture_share_their_names(tmp_path):
    """An older version could not read this kind of file, so each copy was a photo of its own."""
    library = Library()
    library.keep([_seen("one", "s1", None), _seen("two", "s2", None)])
    first, second = library_numbers = [_rows(library, f"SELECT photo FROM file WHERE path = '{p}'")[0][0] for p in ("one", "two")]
    library.say([first], "Mochi")
    library.say([second], "cat")

    library.keep([_seen("one", "s1", "same"), _seen("two", "s2", "same")])

    assert set(_numbers(library).values()) == {min(library_numbers)}
    assert library.labels(min(library_numbers)) == ["Mochi", "cat"]


# --- Gone, or only out of reach ------------------------------------------------------------


def test_a_deleted_photo_is_not_shown_and_comes_back_with_its_names(photos):
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]
    library.say([number], "Mochi")
    shutil.move(photos / "one.jpg", photos.parent / "bin.jpg")

    assert number not in _shown(_scan(photos))

    shutil.move(photos.parent / "bin.jpg", photos / "trip" / "back.jpg")
    library = _scan(photos)
    assert _numbers(library)["back.jpg"] == number
    assert library.labels(number) == ["Mochi"]


def test_a_drive_that_does_not_answer_makes_no_photo_gone(photos, tmp_path):
    other = tmp_path / "stick"
    other.mkdir()
    _photo(other / "three.jpg", 3, second=3)
    _photo(other / "four.jpg", 4, second=4)
    shown = _shown(_scan(photos, other))
    assert len(shown) == 4
    shutil.move(other, tmp_path / "pulled out")
    other.mkdir()  # the place of a stick is still there, and empty
    assert _shown(_scan(photos, other)) == shown
    other.rmdir()  # a scan stops here, but the drive can go while it runs
    FillLibrary([photos, other])([], {})
    assert _shown(Library()) == shown


def test_the_place_of_a_drive_inside_a_folder_leads_nowhere_when_the_drive_is_away(photos, tmp_path):
    drive = tmp_path / "drive"
    (drive / "2024").mkdir(parents=True)
    _photo(drive / "2024" / "deep.jpg", 4, second=4)
    _photo(drive / "three.jpg", 3, second=3)
    _link(photos / "mounted", drive)
    FillLibrary([photos])([], {})
    library = Library()
    library.keep([SeenFile(str(photos / "mounted" / "three.jpg"), 1, 1, "three", None, "photo"),
                  SeenFile(str(photos / "mounted" / "2024" / "deep.jpg"), 1, 1, "deep", None, "photo")])
    drive.rename(tmp_path / "pulled out")

    FillLibrary([photos])([], {})

    assert len(library.paths()) == 2


def test_one_folder_under_two_names_is_one_folder(photos, tmp_path):
    number = _numbers(_scan(photos))["one.jpg"]
    _link(tmp_path / "other name", photos)

    _photo(photos / "one.jpg", 9)
    library = _scan(tmp_path / "other name")

    assert len(library.paths()) == 2
    assert _numbers(library)["one.jpg"] == number
    (photos / "one.jpg").unlink()
    assert list(_numbers(_scan(photos))) == ["two.jpg"]


def test_a_folder_that_only_got_a_capital_letter_is_the_same_folder(photos):
    _photo(photos / "trip" / "four.jpg", 4, second=4)
    library = _scan(photos)
    number, before = _numbers(library)["four.jpg"], len(library.paths())
    (photos / "trip").rename(photos / "Trip")
    library = _scan(photos)
    _photo(photos / "Trip" / "four.jpg", 9, second=4)

    _scan(photos)

    assert str(photos / "Trip" / "four.jpg") in library.paths()
    assert len(library.paths()) == before
    assert _numbers(library)["four.jpg"] == number


def test_a_name_goes_also_when_the_clock_was_put_back(photos, monkeypatch):
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]
    with monkeypatch.context() as ahead:
        ahead.setattr("infrastructure.library.datetime", _clock_in(2040))
        library.say([number], "Mochi")
    library.say([number], "Mochi", is_so=False)

    assert library.labels(number) == []
    library.path.unlink()
    shutil.rmtree(library.copies)
    assert library.labels(number) == []


@pytest.mark.parametrize("at_once", [True, False])
def test_pictures_that_an_older_version_could_not_tell_apart_are_two_photos(at_once):
    library = Library()
    files = [SeenFile("/a.jpg", 1, 1, "a", "old", "photo"), SeenFile("/b.jpg", 1, 1, "b", "old", "photo")]
    library.keep(files)
    assert len(_shown(library)) == 1

    new = [files[0]._replace(picture="new a", recipe="2"), files[1]._replace(picture="new b", recipe="2")]
    library.keep(new if at_once else new[:1])
    if not at_once:
        library.keep(new[1:])

    assert len(set(_numbers(library).values())) == len(_shown(library)) == 2


def test_what_was_said_last_counts_when_two_photos_turn_out_to_be_one():
    library = Library()
    files = [SeenFile("/a.jpg", 1, 1, "a", "old a", "photo"), SeenFile("/b.jpg", 1, 1, "b", "old b", "photo")]
    library.keep(files)
    library.say([1], "Mochi", is_so=False)
    library.say([2], "Mochi")

    library.keep([one._replace(picture="new") for one in files])

    assert library.labels(1) == ["Mochi"]


def test_a_file_that_the_scan_could_not_read_is_still_there(photos):
    shown = _shown(_scan(photos))
    (photos / "one.jpg").unlink()
    FillLibrary([photos])([], {})  # nothing was read
    assert len(_shown(Library())) == len(shown) - 1


def test_a_photo_in_a_folder_that_is_not_scanned_this_time_stays(photos):
    shown = _shown(_scan(photos))
    assert _shown(_scan(photos / "trip")) == shown


# --- What is kept of a file ------------------------------------------------------------------


def test_date_place_and_size_are_kept_and_the_best_copy_speaks_for_all(photos):
    _photo(photos / "a one.jpg", 1, second=None)  # a copy that lost its date
    _photo(photos / "placed.jpg", 5, second=5, place=(34, 135))

    library = _scan(photos)

    numbers = _numbers(library)
    shown = {row[0]: row[1:] for row in _rows(library, "SELECT id, kind, taken, width, height, lat, lon FROM photo")}
    assert numbers["a one.jpg"] == numbers["one.jpg"]
    assert shown[numbers["one.jpg"]] == ("photo", "2024-05-05T10:00:01", 400, 300, None, None)
    assert shown[numbers["placed.jpg"]][-2:] == (34.0, 135.0)


def test_a_live_photo_and_its_clip_know_each_other(tmp_path):
    folder = tmp_path / "photos"
    _live_photo(folder, _clip(CID))
    library = _scan(folder)
    rows = _rows(library, "SELECT kind, live FROM photo ORDER BY kind")
    assert [kind for kind, _ in rows] == ["photo", "video"]
    assert sorted(photo.is_video for photo in library.facts_of_all()) == [False, True]
    assert rows[0][1] is not None
    if shutil.which("exiftool"):  # without it nobody reads the clip
        assert rows[0][1] == rows[1][1]


class _Result:
    """What ``seen_file`` reads of a video."""

    def __init__(self, facts=()):
        self.exif_date, self.facts = datetime(2024, 5, 5, 20, 30), frozenset(facts)


def _tagged(tag: str):
    return type("Extract", (), {"exif_date_tag": tag})()


def test_a_video_has_the_time_of_the_place_it_was_taken_at():
    utc = datetime(2024, 5, 5, 20, 30).replace(tzinfo=library_fill.timezone.utc)
    here = utc.astimezone().replace(tzinfo=None)
    video = _Result()
    recorded = {("recorded", f"{int(utc.timestamp())} 32400")}  # a phone in Japan

    assert library_fill._taken(video, _tagged("QuickTime:CreateDate"), video.facts) == here
    assert library_fill._taken(video, _tagged("QuickTime:CreateDate"), recorded) == datetime(2024, 5, 6, 5, 30)
    assert library_fill._taken(video, _tagged("EXIF:DateTimeOriginal"), video.facts) == video.exif_date


def test_two_places_in_one_file_are_no_place():
    facts = {("lat", 25.0), ("lon", 121.5), ("lat", 34.7), ("lon", 135.5)}
    assert library_fill._place(facts) == (None, None)
    assert library_fill._place({("lat", 25.0), ("lon", 121.5), ("lat", 25.0004)}) == (25.0, 121.5)


# --- Nothing is lost ------------------------------------------------------------------------


def _all_bytes(folder: Path) -> dict[str, tuple[str, int]]:
    return {str(path): (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
            for path in sorted(folder.rglob("*")) if path.is_file()}


def test_no_original_changes(tmp_path):
    folder = tmp_path / "photos"
    for name in ("formats", "format-dup", "live-photo", "videos", "exif-edge", "corrupted"):
        shutil.copytree(SANDBOX / name, folder / name)
    before = _all_bytes(folder)

    library = _scan(folder)
    library.say(sorted(_shown(library)), "everything")
    library.copy()
    _scan(folder)

    assert len(_shown(library)) > 10
    assert _all_bytes(folder) == before


def test_when_the_library_is_deleted_all_that_was_said_is_back(photos):
    library = _scan(photos)
    numbers = _numbers(library)
    library.say([numbers["one.jpg"]], "Mochi")
    library.say(list(numbers.values()), "trip")
    library.say([numbers["two.jpg"]], "trip", is_so=False)
    shutil.rmtree(library.copies)
    library.path.unlink()
    (photos / "one.jpg").rename(photos / "renamed.jpg")

    library = _scan(photos)

    again = _numbers(library)
    assert again["renamed.jpg"] == numbers["one.jpg"]
    assert library.labels(again["renamed.jpg"]) == ["Mochi", "trip"]
    assert library.labels(again["two.jpg"]) == []


@pytest.mark.parametrize("damage", ["start", "middle"])
def test_a_damaged_library_is_made_again_from_its_copy_and_the_text(photos, damage):
    library = _scan(photos)
    numbers = _numbers(library)
    library.say([numbers["one.jpg"]], "before the copy")
    assert library.copy(date(2024, 3, 2))
    library.say([numbers["one.jpg"]], "after the copy")
    data = bytearray(library.path.read_bytes())
    where = slice(0, 4096) if damage == "start" else slice(4096, len(data))
    data[where] = b"\x5a" * len(data[where])
    library.path.write_bytes(data)
    with library.said_path.open("ab") as said:
        said.write(b'{"v": 1, "event": "lab')  # the last line was cut off

    try:
        library.labels(numbers["one.jpg"])
    except sqlite3.DatabaseError:
        pass  # the one who finds the damage; the next one is served

    assert library.labels(numbers["one.jpg"]) == ["after the copy", "before the copy"]
    assert _numbers(library) == numbers
    assert (library.folder / "damaged.sqlite").exists()
    library.say([numbers["one.jpg"]], "on a line of its own")
    library.path.unlink()
    assert "on a line of its own" in library.labels(numbers["one.jpg"])


def test_a_damaged_copy_is_passed_over(photos):
    library = _scan(photos)
    numbers = _numbers(library)
    library.copy(date(2024, 3, 1))
    library.say([numbers["one.jpg"]], "Mochi")
    library.copy(date(2024, 3, 2))
    (library.copies / "library-2024-03-02.sqlite").write_bytes(b"nothing")
    library.path.unlink()

    assert library.labels(numbers["one.jpg"]) == ["Mochi"]
    assert _numbers(library) == numbers


def test_a_name_that_did_not_fit_on_the_disk_is_nowhere(photos, monkeypatch):
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]

    def full(_):
        raise OSError("the disk is full")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        library.say([number], "Mochi")
    assert library.labels(number) == []
    assert library.said_path.read_bytes() == b""


def test_what_was_said_is_there_when_the_app_stopped_before_it_was_in_the_library(photos, monkeypatch):
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]

    def stop(*_):
        raise KeyboardInterrupt

    with monkeypatch.context() as stopped, pytest.raises(KeyboardInterrupt):
        stopped.setattr(library_file, "_say", stop)
        library.say([number], "Mochi")

    assert library.labels(number) == ["Mochi"]


def test_an_edited_photo_keeps_its_names_when_its_copy_was_deleted(photos):
    shutil.copy(photos / "one.jpg", photos / "copy.jpg")
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]
    library.say([number], "Mochi")
    (photos / "copy.jpg").unlink()
    _photo(photos / "one.jpg", 9)  # edited: another picture, the same date

    library = _scan(photos)

    assert _numbers(library)["one.jpg"] == number
    assert library.labels(number) == ["Mochi"]


@pytest.mark.parametrize("order", [["Mochi", "dog", "edited"], ["Mochi", "edited", "dog"], ["Mochi", "dog"]])
def test_the_text_alone_gives_every_name_to_its_photo(photos, order):
    original = (photos / "one.jpg").read_bytes()
    library = _scan(photos)
    number = {"Mochi": _numbers(library)["one.jpg"]}
    library.say([number["Mochi"]], "Mochi")
    _photo(photos / "one.jpg", 9)
    _scan(photos)
    (photos / "before.jpg").write_bytes(original)
    number |= {"edited": number["Mochi"], "dog": _numbers(_scan(photos))["before.jpg"]}
    for said in order[1:]:
        library.say([number[said]], said)
    shutil.rmtree(library.copies)
    library.path.unlink()

    numbers = _numbers(_scan(photos))

    assert library.labels(numbers["one.jpg"]) == sorted(set(order) - {"dog"})
    assert library.labels(numbers["before.jpg"]) == ["dog"]


def test_the_text_knows_which_photos_were_joined():
    library = Library()
    files = [SeenFile("/a.jpg", 1, 1, "a", "old a", "photo"), SeenFile("/b.jpg", 1, 1, "b", "old b", "photo")]
    library.keep(files)
    library.say([2], "Mochi")
    library.keep([one._replace(picture="new", recipe="2") for one in files])
    library.path.unlink()

    assert library.labels(1) == ["Mochi"]
    assert library.labels(2) == []


def test_an_edited_and_renamed_photo_keeps_its_number_when_the_original_is_put_back(photos):
    original = (photos / "one.jpg").read_bytes()
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]
    library.say([number], "Mochi")
    _photo(photos / "one.jpg", 9)
    _scan(photos)
    (photos / "one.jpg").rename(photos / "z edited.jpg")
    (photos / "one.jpg").write_bytes(original)

    numbers = _numbers(_scan(photos))

    assert numbers["z edited.jpg"] == number != numbers["one.jpg"]


@pytest.mark.parametrize("now", ["gone", "an older one"])
def test_the_text_file_is_made_whole_again(photos, now):
    library = _scan(photos)
    numbers = _numbers(library)
    library.say([numbers["one.jpg"]], "Mochi")
    older = library.said_path.read_bytes()
    library.say([numbers["one.jpg"]], "Mochi", is_so=False)
    library.say([numbers["two.jpg"]], "dog")
    library.said_path.unlink()
    if now == "an older one":
        library.said_path.write_bytes(older)

    _scan(photos)
    for path in (library.path, *library.copies.iterdir()):
        path.unlink()

    assert library.labels(numbers["one.jpg"]) == []
    assert library.labels(numbers["two.jpg"]) == ["dog"]


def test_a_line_that_makes_no_sense_is_skipped(photos):
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]
    with library.said_path.open("a", encoding="utf-8") as said:
        for line in ('{"event": "label", "photo": 1, "contents": [null], "said": "x", "is_so": true, "at": "2027-01-01"}',
                     '{"event": "label", "photo": 99999999999999999999, "contents": ["a"], "said": "x", "is_so": true, "at": "2027-01-01"}',
                     '{"event": "label", "photo": 1, "contents": ["a"], "said": "x", "is_so": true, "at": "soon"}',
                     '{"event": "joined", "photo": 1, "into": 1}', '{"event": "dance"}', "[]", "nonsense"):
            said.write(line + "\n")
    library.say([number], "Mochi")

    assert library.labels(number) == ["Mochi"]


@pytest.mark.parametrize("with_copy", [True, False])
def test_names_stay_apart_when_the_picture_before_an_edit_came_back(photos, with_copy):
    original = (photos / "one.jpg").read_bytes()
    library = _scan(photos)
    edited = _numbers(library)["one.jpg"]
    library.say([edited], "Mochi")
    _photo(photos / "one.jpg", 9)
    _scan(photos)
    (photos / "before.jpg").write_bytes(original)
    _scan(photos)
    before = _numbers(library)["before.jpg"]
    library.copy()
    library.say([edited], "Mochi", is_so=False)
    library.say([edited], "edited")
    library.say([before], "dog")
    if not with_copy:
        shutil.rmtree(library.copies)
    library.path.unlink()

    library = _scan(photos)

    numbers = _numbers(library)
    assert numbers["one.jpg"] == edited and numbers["before.jpg"] == before
    assert library.labels(edited) == ["edited"]
    assert library.labels(before) == ["dog"]


def test_two_windows_of_the_app_start_at_once(photos):
    wanted = _numbers(_scan(photos))
    for path in (Library().path, *Library().copies.iterdir()):
        path.unlink()
    troubles: list[BaseException] = []

    def work(number: int) -> None:
        try:
            for time in range(5):
                Library().say([library_numbers[0]], f"{number} {time}")
                Library().copy()
        except BaseException as error:  # noqa: BLE001
            troubles.append(error)

    library_numbers = list(_numbers(_scan(photos)).values())
    assert len(library_numbers) == len(wanted)
    Library().path.unlink()
    threads = [threading.Thread(target=work, args=(number,)) for number in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert troubles == []
    assert len(Library().labels(library_numbers[0])) == 20


@pytest.mark.parametrize("what", ["library", "copy"])
def test_an_empty_file_is_a_damaged_one(photos, what):
    library = _scan(photos)
    numbers = _numbers(library)
    library.say([1], "Mochi")
    library.copy(date(2024, 3, 2))
    library.say([2], "Mochi")
    library.copy(date(2024, 3, 3))
    library.path.write_bytes(b"")
    if what == "copy":
        (library.copies / "library-2024-03-03.sqlite").write_bytes(b"")

    assert library.labels(1) == library.labels(2) == ["Mochi"]
    assert _numbers(library) == numbers


def test_a_copy_made_with_a_wrong_clock_is_not_the_newest(photos):
    library = _scan(photos)
    library.copy(date(2035, 1, 1))
    _photo(photos / "three.jpg", 3, second=3)
    numbers = _numbers(_scan(photos))
    library.copy(date(2024, 3, 2))
    library.path.unlink()

    assert set(library.paths()) == {str(path) for path in photos.rglob("*.jpg")}
    assert _numbers(library) == numbers


def test_a_copy_a_day_when_something_changed_and_older_ones_grow_thin(photos):
    library = _scan(photos)
    number = _numbers(library)["one.jpg"]
    shutil.rmtree(library.copies)
    start = date(2026, 1, 1)
    for day in range(300):
        library.say([number], "Mochi", is_so=bool(day % 2))
        assert library.copy(start + timedelta(day))
        assert not library.copy(start + timedelta(day)), "nothing has changed since"

    names = sorted(path.stem[len("library-"):] for path in library.copies.iterdir())

    assert names[-5:] == [(start + timedelta(day)).isoformat() for day in range(295, 300)]
    assert names[:-5] == ["2026-05-31", "2026-06-30", "2026-07-31", "2026-08-31", "2026-09-30", "2026-10-22"]


def test_a_library_of_a_newer_version_is_left_as_it_is(photos):
    library = _scan(photos)
    with closing(sqlite3.connect(library.path)) as db:
        db.execute(f"PRAGMA user_version = {VERSION + 1}")
    before = library.path.read_bytes()

    _scan(photos)  # the scan itself is fine

    with pytest.raises(NewerLibrary):
        library.labels(1)
    assert library.path.read_bytes() == before


def test_a_scan_goes_on_when_the_library_cannot_be_written(photos, tmp_path):
    (tmp_path / "app").mkdir(exist_ok=True)
    (tmp_path / "app" / "library").write_bytes(b"a file is in the way")
    bus = _SpyBus()
    run_pipeline(ScanConfig(sources={"a": photos}, output_path=tmp_path / "list.sqlite", workers=1),
                 _CancelToken(), bus, keep_facts=FillLibrary([photos]))
    assert bus.finished_paths


def test_a_scan_that_finds_nothing_new_writes_nothing(photos):
    library = _scan(photos)
    before = _rows(library, "SELECT changes FROM about")
    _scan(photos)
    assert _rows(library, "SELECT changes FROM about") == before
