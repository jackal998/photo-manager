"""The small pictures of the library: made in the background from made-up photos, and kept."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time

from PIL import Image
import pytest

from core.app_service import library_pictures
from core.app_service.library_pictures import AWAY, FULL, PAUSED, READY, PictureMaker
from infrastructure import made_file, made_pictures
from infrastructure.image_service import ImageService, NoLongerWanted
from infrastructure.library import Library
from infrastructure.made_pictures import Made, MadePictures
from tests.test_library import _app_data, _numbers, _photo, _scan, photos  # noqa: F401 - fixtures


@pytest.fixture
def start(tmp_path):
    """Starts a maker over the library, as the app does."""
    made = []

    def _start(make=None, is_busy=lambda: False) -> PictureMaker:
        made.append(PictureMaker(Library(), MadePictures(), make or ImageService().make, is_busy))
        made[-1].look_again()
        return made[-1]

    yield _start
    for one in made:
        one.end()


def _wait(maker: PictureMaker, state: str) -> dict:
    until = time.monotonic() + 15
    while maker.status()["state"] != state or (state == READY and maker.status()["done"] < maker.status()["all"]):
        assert time.monotonic() < until, maker.status()
        time.sleep(0.01)
    return maker.status()


def _forget_all() -> None:
    MadePictures().forget_others(())


def _jpeg(width: int = 40, height: int = 30) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "teal").save(out, "JPEG")
    return out.getvalue()


def test_every_photo_gets_a_small_picture_and_no_file_is_touched(photos, start):
    upright = _photo(photos / "upright.jpg", 3, second=3)
    with Image.open(upright) as image:
        exif = image.getexif()
        exif[0x0112] = 6  # the camera was held on its side
        image.save(upright, exif=exif)
    before = {path: path.read_bytes() for path in photos.rglob("*.jpg")}
    library = _scan(photos)
    _forget_all()

    maker = start()
    status = _wait(maker, READY)

    numbers = _numbers(library)
    assert status["done"] == status["all"] == len(set(numbers.values()))
    with Image.open(io.BytesIO(maker.picture_of(numbers["upright.jpg"]))) as small:
        assert small.size == (300, 400)
    assert maker.picture_of(numbers["one.jpg"])
    assert before == {path: path.read_bytes() for path in photos.rglob("*.jpg")}


def test_the_pictures_a_scan_made_are_not_made_again(photos, start):
    _scan(photos)
    asked = []

    _wait(start(lambda path, side, wanted: asked.append(path)), READY)

    assert asked == []


def test_it_goes_on_where_it_was_and_pausing_holds_it(photos, start):
    for number in range(40):
        _photo(photos / f"many {number}.jpg", 100 + number, second=number)
    _scan(photos)
    _forget_all()
    asked: list[str] = []
    held = threading.Event()

    def make(path, side, wanted):
        asked.append(path)
        held.wait(5)
        return _jpeg()

    first = start(make)
    while len(asked) < 2:
        time.sleep(0.01)
    first.pause(True)
    held.set()
    _wait(first, PAUSED)
    while first.status()["done"] < 2:  # those it was at
        time.sleep(0.01)
    time.sleep(0.2)
    assert len(asked) == 2
    first.end()

    _wait(start(make), READY)

    assert len(asked) == len(set(asked)) == 42


def test_a_scan_goes_first(photos, start):
    _scan(photos)
    _forget_all()
    is_scanning, asked = [True], []
    maker = start(lambda path, side, wanted: asked.append(path) or _jpeg(), lambda: is_scanning[0])

    time.sleep(0.2)
    assert asked == []
    is_scanning[0] = False
    maker.look_again()

    _wait(maker, READY)
    assert len(asked) == 2


def test_a_drive_that_is_away_says_nothing_about_the_photos(photos, start):
    library = _scan(photos)
    _forget_all()
    photos.rename(photos.with_name("unplugged"))
    maker = start()

    _wait(maker, AWAY)
    assert maker.picture_of(_numbers(library)["one.jpg"]) is None

    photos.with_name("unplugged").rename(photos)
    maker.look_again()
    assert _wait(maker, READY)["done"] == 2


def test_a_folder_that_is_gone_does_not_hold_up_the_others(photos, start):
    (photos / "gone").mkdir()
    for number in range(30):  # the newest ones, so they come first
        _photo(photos / "gone" / f"{number}.jpg", 100 + number, second=30 + number)
    _scan(photos)
    _forget_all()
    shutil.rmtree(photos / "gone")

    assert _wait(start(), AWAY) == {"state": AWAY, "done": 2, "all": 32}


class _Sleeping:
    """A network drive that is switched off: each question to it waits."""

    def __init__(self, monkeypatch, photos: Path) -> None:
        self.asked, self.is_on = 0, threading.Event()
        exists, drive = os.path.exists, photos.anchor

        def ask(path) -> bool:
            if path != drive:
                return exists(path)
            self.asked += 1
            return self.is_on.wait(20)

        monkeypatch.setattr(library_pictures.os.path, "exists", ask)
        monkeypatch.setattr(library_pictures, "_PATIENCE_S", 0.5)


def test_a_drive_that_does_not_answer_is_asked_once_and_counts_when_it_wakes_up(photos, start, monkeypatch):
    for number in range(30):
        _photo(photos / f"many {number}.jpg", 100 + number, second=number)
    numbers = _numbers(_scan(photos))
    _forget_all()
    drive = _Sleeping(monkeypatch, photos)
    maker = start()
    try:
        _wait(maker, AWAY)
        before = time.monotonic()
        assert {maker.picture_of(number) for number in numbers.values()} == {None}
        assert time.monotonic() - before < len(numbers) * library_pictures._PATIENCE_S / 2  # not each for itself
        assert drive.asked == 1
    finally:
        drive.is_on.set()

    assert _wait(maker, READY)["done"] == len(numbers)  # by itself, although the next look was minutes away


def test_a_drive_that_is_back_is_taken_up_although_another_one_stays_away(photos, start):
    _scan(photos)
    _forget_all()
    (photos / "trip").rename(photos.with_name("card"))
    (photos / "one.jpg").rename(photos.with_name("one.jpg"))
    maker = start()
    maker.drives_are_away({"N:", "E:"})
    _wait(maker, AWAY)

    photos.with_name("one.jpg").rename(photos / "one.jpg")
    maker.drives_are_away({"E:"})

    until = time.monotonic() + 10
    while maker.status()["done"] < 1:
        assert time.monotonic() < until, maker.status()
        time.sleep(0.01)


def test_a_photo_that_is_exchanged_while_it_is_read_is_not_kept_as_the_old_one(photos):
    library, one = _scan(photos), photos / "one.jpg"
    _forget_all()
    number, sha256 = _numbers(library)["one.jpg"], hashlib.sha256(one.read_bytes()).hexdigest()

    other = _photo(photos / "other.jpg", 8, second=8)

    def make(path: str, side: int, is_wanted) -> bytes | None:
        if other.exists():
            os.replace(other, one)
        return ImageService().make(path, side, is_wanted)

    assert PictureMaker(library, MadePictures(), make, lambda: False).picture_of(number)
    assert MadePictures().get(sha256) is None


def test_a_file_that_another_program_holds_is_tried_again(photos, start, monkeypatch):
    _scan(photos)
    _forget_all()
    with monkeypatch.context() as held:
        held.setattr(library_pictures, "_can_be_read", lambda path: False)
        maker = start(lambda path, side, wanted: None)
        _wait(maker, AWAY)

    assert MadePictures().without() == set()


def test_the_page_gets_a_picture_before_its_turn(photos, start):
    number = _numbers(_scan(photos))["two.jpg"]
    _forget_all()
    maker = start(is_busy=lambda: True)

    assert maker.picture_of(number)

    shutil.rmtree(photos)
    assert maker.picture_of(number)  # kept: it is there without the drive
    assert maker.picture_of(12345) is None


def test_the_others_wait_while_the_page_waits_for_a_picture(photos):
    library = _scan(photos)
    _forget_all()
    number = _numbers(library)["two.jpg"]
    page_reads, go_on, read = threading.Event(), threading.Event(), []

    def make(path: str, side: int, is_wanted) -> bytes:
        read.append(Path(path).name)
        if len(read) == 1:
            page_reads.set()
            go_on.wait(10)
        return _jpeg()

    maker = PictureMaker(library, MadePictures(), make)
    page = threading.Thread(target=maker.picture_of, args=(number,))
    page.start()
    try:
        assert page_reads.wait(10)
        maker.look_again()
        time.sleep(0.5)
        assert read == ["two.jpg"]
        before = maker.status()["done"]
        go_on.set()
        page.join()
        assert maker.status()["done"] == before + 1  # before the others go on
        _wait(maker, READY)
        assert sorted(read) == ["one.jpg", "two.jpg"]
    finally:
        go_on.set()
        page.join()
        maker.end()


def test_a_request_of_the_page_that_hangs_does_not_hold_up_the_others_for_good(photos, monkeypatch):
    monkeypatch.setattr(library_pictures, "_PAGE_HANGS_S", 0.2)
    library = _scan(photos)
    _forget_all()
    page_reads, go_on = threading.Event(), threading.Event()

    def make(path: str, side: int, is_wanted) -> bytes:
        if not page_reads.is_set():
            page_reads.set()
            go_on.wait(20)
        return _jpeg()

    maker = PictureMaker(library, MadePictures(), make)
    page = threading.Thread(target=maker.picture_of, args=(_numbers(library)["two.jpg"],))
    page.start()
    try:
        assert page_reads.wait(10)
        maker.look_again()
        _wait(maker, READY)
        assert page.is_alive()
    finally:
        go_on.set()
        page.join()
        maker.end()


def test_a_copy_that_is_held_is_tried_again_although_the_other_one_was_changed(photos, start, monkeypatch):
    other = photos / "trip" / "again.jpg"
    shutil.copy2(photos / "one.jpg", other)
    _scan(photos)
    _forget_all()
    _photo(other, 9, second=1)
    monkeypatch.setattr(library_pictures, "_can_be_read", lambda path: False)
    maker = start(lambda path, side, wanted: None if Path(path).name == "one.jpg" else _jpeg())

    _wait(maker, AWAY)


def test_a_file_that_changed_since_the_scan_is_shown_but_not_kept(photos, start):
    number = _numbers(_scan(photos))["one.jpg"]
    _forget_all()
    _photo(photos / "one.jpg", 9, quality=40)
    maker = start(is_busy=lambda: True)

    assert maker.picture_of(number)
    assert MadePictures().sizes() == {}


def test_what_nobody_can_make_is_not_tried_all_the_time(photos, start, monkeypatch):
    number = _numbers(_scan(photos))["one.jpg"]
    _forget_all()
    asked = []

    def cannot(path, side, wanted):
        asked.append(path)

    _wait(start(cannot), READY)
    _wait(maker := start(cannot), READY)
    assert maker.picture_of(number) == b""
    assert len(asked) == 2

    monkeypatch.setattr(made_pictures, "_today", lambda: 10**6)
    _wait(start(cannot), READY)
    assert len(asked) == 4


def test_the_disk_is_not_filled(photos, start, monkeypatch):
    _scan(photos)
    _forget_all()
    monkeypatch.setattr(made_file, "ROOM_LEFT", 2**62)

    _wait(start(), FULL)

    assert MadePictures().sizes() == {}


def test_pictures_of_photos_that_are_gone_are_not_kept(photos, start):
    _scan(photos)
    (photos / "one.jpg").unlink()
    _scan(photos)

    _wait(start(), READY)

    assert len(MadePictures().sizes()) == 1


def test_a_damaged_file_of_pictures_is_made_again(tmp_path):
    pictures = MadePictures()
    pictures.keep([Made("a", _jpeg())])
    path = tmp_path / "app" / "library" / "pictures.sqlite"
    path.write_bytes(b"not a database" * 1000)

    with pytest.raises(sqlite3.DatabaseError):
        pictures.get("a")

    assert pictures.get("a") is None
    pictures.keep([Made("a", _jpeg(50, 20))])
    assert pictures.sizes() == {"a": (50, 20)}


def test_reading_does_not_write(tmp_path):
    """Catches: each of a hundred pictures on the page waits for the disk, as its read writes the file."""
    pictures = MadePictures(tmp_path)
    pictures.keep([Made("a", _jpeg())], ["b"])
    before = _changes_of(tmp_path)

    assert pictures.get("a") == _jpeg() and pictures.get("b") == b"" and pictures.get("c") is None
    assert (pictures.sizes(), pictures.without()) == ({"a": (40, 30)}, {"b"})

    assert _changes_of(tmp_path) == before


def _changes_of(folder: Path) -> bytes:
    """SQLite counts there how often the file was written."""
    return (folder / "pictures.sqlite").read_bytes()[24:28]


def test_a_file_of_pictures_that_was_deleted_while_the_app_runs_is_made_again(tmp_path):
    pictures = MadePictures(tmp_path)
    pictures.keep([Made("a", _jpeg())])
    (tmp_path / "pictures.sqlite").unlink()

    assert pictures.get("a") is None and pictures.sizes() == {}
    pictures.keep([Made("a", _jpeg())])
    assert pictures.get("a") == _jpeg()


def test_an_empty_file_of_pictures_is_made_ready_while_the_app_runs(tmp_path):
    """Another window of the app was ended just after it had begun the file."""
    pictures = MadePictures(tmp_path)
    pictures.keep([Made("a", _jpeg())])
    (tmp_path / "pictures.sqlite").write_bytes(b"")

    with pytest.raises(sqlite3.OperationalError):
        pictures.get("a")

    pictures.keep([Made("a", _jpeg())])
    assert pictures.get("a") == _jpeg()


def test_an_edit_that_a_scan_takes_in_meanwhile_is_not_kept_as_the_photo_before(photos, start, monkeypatch):
    for number in range(4):
        _photo(photos / f"new {number}.jpg", 30 + number, second=30 + number)
    library, one = _scan(photos), photos / "one.jpg"  # the oldest comes last
    _forget_all()
    before = hashlib.sha256(one.read_bytes()).hexdigest()
    begun, is_scanned = threading.Event(), threading.Event()

    def make(path: str, side: int, is_wanted) -> bytes | None:
        begun.set()
        is_scanned.wait(10)
        return ImageService().make(path, side, is_wanted)

    kept, keep = set(), MadePictures.keep
    maker = start(make)
    assert begun.wait(10)
    _photo(one, 9, second=1)
    _scan(photos)
    _forget_all()
    monkeypatch.setattr(MadePictures, "keep", lambda self, made, *more: (kept.update(one.sha256 for one in made), keep(self, made, *more)))
    is_scanned.set()
    maker.look_again()  # as the end of a scan does
    _wait(maker, READY)

    assert before not in kept and library.files_of(_numbers(library)["one.jpg"])[0] in kept


def test_another_copy_is_read_when_one_goes_while_it_is_read(photos, start):
    shutil.copy2(photos / "one.jpg", photos / "trip" / "again.jpg")
    library = _scan(photos)
    _forget_all()
    asked = []

    def make(path: str, side: int, is_wanted) -> bytes | None:
        asked.append(path)
        if len(asked) == 1:
            os.unlink(path)
            return None
        return ImageService().make(path, side, is_wanted)

    maker = PictureMaker(library, MadePictures(), make)

    assert maker.picture_of(_numbers(library)["one.jpg"])
    assert len(set(asked)) == 2


def test_a_changed_file_is_not_read_in_the_background(photos, start):
    _scan(photos)
    _forget_all()
    _photo(photos / "one.jpg", 9, second=1)
    asked = []
    maker = start(lambda path, side, wanted: asked.append(Path(path).name) or _jpeg())
    _until_done(maker, 1)
    maker.look_again()
    time.sleep(0.3)

    assert asked == ["two.jpg"]


def _until_done(maker: PictureMaker, number: int) -> None:
    until = time.monotonic() + 10
    while maker.status()["done"] < number:
        assert time.monotonic() < until, maker.status()
        time.sleep(0.01)


def test_the_room_of_pictures_that_go_is_given_back(tmp_path):
    pictures = MadePictures()
    noise = [Image.effect_noise((400, 400), 90 + number) for number in range(40)]
    for number, image in enumerate(noise):
        out = io.BytesIO()
        image.save(out, "JPEG")
        pictures.keep([Made(str(number), out.getvalue())])
    path = tmp_path / "app" / "library" / "pictures.sqlite"

    def pages() -> int:
        with closing(sqlite3.connect(path)) as db:
            return db.execute("PRAGMA page_count").fetchone()[0]

    full = pages()
    pictures.forget_others({"0"})
    assert pages() < full / 4


# --- Moments of videos, for the search by words ------------------------------------------------


@pytest.fixture
def film(photos):  # noqa: F811
    """A file that is a video by its name. What it shows is made up in each test."""
    path = photos / "film.mp4"
    path.write_bytes(b"a film")
    _scan(photos)
    return path


def _moments_maker(make_moments, is_deleting=lambda: False, wants=lambda: True) -> PictureMaker:
    return PictureMaker(
        Library(), MadePictures(), lambda *_: _jpeg(), is_deleting=is_deleting, make_moments=make_moments, wants_moments=wants)


def _run_once(maker: PictureMaker) -> None:
    maker.look_again()
    _until(lambda: maker.status()["state"] == READY)
    maker.end()


def _until(is_so) -> None:
    end = time.monotonic() + 15
    while not is_so():
        assert time.monotonic() < end, "it did not come to that"
        time.sleep(0.01)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_only_a_video_gets_moments_once_and_only_when_somebody_wants_to_search(film):
    asked = []

    def make(path, _side, _is_wanted):
        asked.append(path)
        return [b"start", b"middle", b"end"]

    _run_once(_moments_maker(make, wants=lambda: False))
    assert asked == []

    for _ in range(2):
        _run_once(_moments_maker(make))
    assert asked == [str(film)]
    assert MadePictures().moments(_sha(film)) == [b"start", b"middle", b"end"]
    assert MadePictures().with_moments() == {_sha(film)}


def test_a_video_is_let_go_for_a_clearing_and_its_moments_are_made_afterwards(film, monkeypatch):
    """Catches: Windows cannot delete a video that is being read, or what was broken off is taken for all there is."""
    monkeypatch.setattr(library_pictures, "_STAND_BACK_S", 0.05)
    is_deleting, is_reading, rounds = threading.Event(), threading.Event(), []

    def make(_path, _side, is_wanted):
        rounds.append(1)
        is_reading.set()
        if len(rounds) == 1:
            _until(lambda: not is_wanted())
            return [b"only the start"]
        return [b"start", b"end"]

    maker = _moments_maker(make, is_deleting=is_deleting.is_set)
    maker.look_again()
    assert is_reading.wait(15)
    is_deleting.set()
    before = time.monotonic()
    maker.let_go()
    assert time.monotonic() - before < 5
    assert MadePictures().moments(_sha(film)) == []
    is_deleting.clear()
    _until(lambda: maker.status()["state"] == READY)
    maker.end()
    assert MadePictures().moments(_sha(film)) == [b"start", b"end"]


def test_a_video_that_nobody_can_read_is_tried_again_after_some_days(film, monkeypatch):
    asked = []
    for day in (100, 101, 104):
        monkeypatch.setattr(made_pictures, "_today", lambda day=day: day)
        _run_once(_moments_maker(lambda *_: asked.append(1) or []))
    assert len(asked) == 2
    assert MadePictures().moments(_sha(film)) == []


def test_a_moment_that_did_not_come_is_tried_again_after_some_days_and_the_others_are_used_meanwhile(film, monkeypatch):
    asked, answers = [], iter([[b"a", b"", b"c"], [b"a", b"b", b"c"]])
    for day, moments in ((100, 2), (101, 2), (104, 3), (108, 3)):
        monkeypatch.setattr(made_pictures, "_today", lambda day=day: day)
        _run_once(_moments_maker(lambda *_: asked.append(1) or next(answers)))
        assert MadePictures().how_many_moments() == {_sha(film): moments}
    assert len(asked) == 2


def test_a_second_try_that_brings_less_takes_nothing_away(film, monkeypatch):
    """Catches: a slow drive at the second try throws away the good moments of the first."""
    answers = iter([[b"a", b"", b"c"], [b"", b"", b""], [], [b"", b"b", b""]])
    for day, moments in ((100, [b"a", b"c"]), (104, [b"a", b"c"]), (108, [b"a", b"c"]), (112, [b"a", b"b", b"c"])):
        monkeypatch.setattr(made_pictures, "_today", lambda day=day: day)
        _run_once(_moments_maker(lambda *_: next(answers)))
        assert MadePictures().moments(_sha(film)) == moments
    monkeypatch.setattr(made_pictures, "_today", lambda: 200)
    assert MadePictures().with_moments() == {_sha(film)}  # complete: not due again


def test_when_the_user_pauses_the_search_no_further_video_is_opened(film, monkeypatch):
    monkeypatch.setattr(library_pictures, "_AT_ONCE", 1)
    (film.parent / "another.mp4").write_bytes(film.read_bytes() + b"more")
    _scan(film.parent)
    asked, is_wanted = [], threading.Event()
    is_wanted.set()

    def make(path, *_):
        asked.append(path)
        is_wanted.clear()
        return [b"start"]

    _run_once(_moments_maker(make, wants=is_wanted.is_set))
    assert len(asked) == 1
    is_wanted.set()
    _run_once(_moments_maker(make, wants=is_wanted.is_set))
    assert len(asked) == 2


def test_an_error_nobody_thought_of_does_not_ask_for_the_same_video_without_end(film):
    asked = []

    def make(*_):
        asked.append(1)
        raise ValueError("odd")
    _run_once(_moments_maker(make))
    assert len(asked) == 1


def test_new_photos_come_before_the_moments_and_the_search_does_not_wait_for_these(film, photos):  # noqa: F811
    """Catches: after a visit to an empty place the user waits until hours of films are read."""
    (photos / "film2.mp4").write_bytes(b"another film")
    (photos / "film3.mp4").write_bytes(b"a third film")
    _scan(photos)
    order, may_go_on = [], threading.Semaphore(0)

    def make_moments(path, *_):
        order.append("moments")
        may_go_on.acquire(timeout=15)
        return [path.encode()]

    told = []
    maker = PictureMaker(Library(), MadePictures(), lambda *_: order.append("small") or _jpeg(), tell=lambda: told.append(len(order)),
                         make_moments=make_moments, wants_moments=lambda: True)
    maker.look_again()
    _until(lambda: order.count("moments") == 2)
    assert told and "moments" not in order[:told[0]]  # the small ones can be looked at already
    maker._missing.add("on a drive that is away")
    assert not maker.is_behind()
    (photos / "new.mp4").write_bytes(b"a new film")  # of a photo the scan itself makes the small picture
    _scan(photos)
    before = len(order)
    maker.look_again()
    may_go_on.release(9)
    _until(lambda: "moments" in order[before:])
    maker.end()
    assert order[before:][0] == "small"


def test_a_clearing_breaks_off_the_picture_of_a_video_that_the_page_waits_for(film):
    """Catches: Windows cannot delete the video, because the page is just reading it."""
    is_deleting, is_reading, answers = threading.Event(), threading.Event(), []

    def make(path, _side, is_wanted):
        is_reading.set()
        _until(lambda: not is_wanted())
        raise NoLongerWanted(path)
    maker = PictureMaker(Library(), MadePictures(), make, is_deleting=is_deleting.is_set)
    page = threading.Thread(target=lambda: answers.append(maker.picture_of(_numbers(Library())["film.mp4"])))
    page.start()
    assert is_reading.wait(15)
    is_deleting.set()
    before = time.monotonic()
    maker.let_go()
    page.join(15)
    assert time.monotonic() - before < 5
    assert answers == [None]


def test_closing_the_app_breaks_off_a_video(film):
    is_reading, ended = threading.Event(), []

    def make(_path, _side, is_wanted):
        is_reading.set()
        _until(lambda: not is_wanted())
        ended.append(1)
        return []
    maker = _moments_maker(make)
    maker.look_again()
    assert is_reading.wait(15)
    maker.end()
    assert ended and MadePictures().how_many_moments() == {}


def test_the_moments_of_a_video_that_is_gone_are_not_kept(film, photos):  # noqa: F811
    sha256 = _sha(film)
    _run_once(_moments_maker(lambda *_: [b"start"]))
    film.unlink()
    _scan(photos)
    _run_once(_moments_maker(lambda *_: [b"start"]))
    assert MadePictures().moments(sha256) == []
