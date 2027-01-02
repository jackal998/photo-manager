"""Reading the photos for letters in the background: real scans of made-up photos, a reader that says how large they are."""
from __future__ import annotations

import threading
import time

from PIL import Image
import pytest

from core.app_service import library_letters, library_pictures
from core.app_service.library_letters import LetterReading
from core.app_service.library_pictures import READY, PictureMaker
from infrastructure.image_service import ImageService, NoLongerWanted
from infrastructure.letters import Letters
from infrastructure.library import Library
from infrastructure.made_pictures import MadePictures
from tests.test_library import _app_data, _photo, _scan, photos  # noqa: F401 - fixtures
from tests.test_library_pictures import _jpeg, _sha
from tests.waits import until


class _Model:
    def __init__(self, say=lambda image: f"{max(image.size)} wide"):
        self.say, self.read_so_far, self.is_there = say, 0, False

    def be_ready(self):
        self.is_there = True

    def let_go(self):
        self.is_there = False

    def read(self, image, is_wanted):
        self.read_so_far += 1
        return [self.say(image)]


@pytest.fixture
def start():
    """Starts a maker over the library, as the app does."""
    made = []

    def _start(model, wants=lambda: True, is_deleting=lambda: False) -> PictureMaker:
        pictures = MadePictures()
        maker = PictureMaker(Library(), pictures, ImageService().make, is_deleting=is_deleting,
                             make_moments=lambda *_: [_jpeg(300), b"", _jpeg(200)], wants_moments=lambda: True)
        maker.letters = LetterReading(pictures, Letters(), model, wants)
        maker.look_again()
        made.append(maker)
        return maker

    yield _start
    for one in made:
        one.end()


@pytest.fixture
def library(photos):  # noqa: F811
    """A large photo, the small ones of the fixture, and a video."""
    Image.new("RGB", (2400, 1600), "white").save(photos / "sign.jpg")
    (photos / "film.mp4").write_bytes(b"a film")
    _scan(photos)
    return photos


def _done(maker: PictureMaker) -> None:
    until(lambda: maker.status()["state"] == READY, maker.status)


def test_each_original_is_read_once_and_a_video_by_its_moments(library, start):
    """Catches: the small picture is read in place of the original, or everything again after a restart."""
    model = _Model()
    _done(start(model))

    texts = Letters().all()
    assert texts[_sha(library / "sign.jpg")] == "960 wide"
    assert texts[_sha(library / "film.mp4")] == "300 wide\n200 wide"
    assert len(texts) == len(Library().pictures_wanted())
    assert not model.is_there

    again = _Model()
    _done(start(again))
    assert again.read_so_far == 0


def test_no_original_is_opened_when_letters_are_not_wanted(library, start):
    model = _Model()
    _done(start(model, wants=lambda: False))

    assert model.read_so_far == 0 and not Letters().how_many_pictures()


def test_a_photo_is_not_held_while_it_is_read_and_a_clearing_stops_the_reading(library, start, monkeypatch):
    """Catches: Windows cannot delete a photo of a page of text, for it takes seconds to read."""
    monkeypatch.setattr(library_pictures, "_STAND_BACK_S", 0.01)
    reading, is_deleting = threading.Event(), threading.Event()

    class Slow(_Model):
        def read(self, image, is_wanted):
            self.read_so_far += 1
            reading.set()
            until(lambda: not is_wanted() or not is_deleting.is_set() and self.may_go_on)
            if not is_wanted():
                raise NoLongerWanted
            return ["read"]
        may_go_on = False

    model = Slow()
    maker = start(model, is_deleting=is_deleting.is_set)
    assert reading.wait(10)
    is_deleting.set()
    before = time.monotonic()
    maker.let_go()
    assert time.monotonic() - before < 2
    until(lambda: maker.status()["state"] != "working")
    assert not Letters().how_many_pictures()

    model.may_go_on = True
    is_deleting.clear()
    _done(maker)
    assert set(Letters().all().values()) == {"read"}
    assert len(Letters().all()) == len(Library().pictures_wanted())


def test_new_photos_get_their_small_pictures_before_the_letters_of_the_old_ones(library, start, monkeypatch):
    monkeypatch.setattr(library_letters, "AT_ONCE", 1)
    gate, held = threading.Semaphore(1), threading.Event()

    def say(_image):
        held.set()
        gate.acquire()
        return "read"

    maker = start(_Model(say))
    until(lambda: held.is_set() and maker.is_at_extras())
    _photo(library / "new.jpg", 77, second=7)
    _scan(library)
    MadePictures().forget_others(MadePictures().sizes().keys() - {_sha(library / "new.jpg")})
    maker.look_again()
    gate.release()
    until(lambda: _sha(library / "new.jpg") in MadePictures().sizes())
    assert len(Letters().how_many_pictures()) < len(Library().pictures_wanted())
    gate.release(50)
    _done(maker)
    assert len(Letters().how_many_pictures()) == len(Library().pictures_wanted())


def test_the_letters_of_the_photos_do_not_wait_for_a_slow_video(library):
    """Catches: with a thousand videos no photo is read for hours."""
    film, go_on = _sha(library / "film.mp4"), threading.Event()
    pictures = MadePictures()
    maker = PictureMaker(Library(), pictures, ImageService().make, wants_moments=lambda: True,
                         make_moments=lambda *_: [_jpeg(300)] if go_on.wait(30) else [])
    maker.letters = LetterReading(pictures, Letters(), _Model(), lambda: True)
    maker.look_again()
    try:
        until(lambda: len(Letters().how_many_pictures()) == len(Library().pictures_wanted()) - 1)
        assert film not in Letters().how_many_pictures()
        go_on.set()
        _done(maker)
        assert Letters().all()[film] == "300 wide"
    finally:
        go_on.set()
        maker.end()


def test_a_reader_that_cannot_be_loaded_keeps_no_video_from_its_moments(library, start):
    class Broken(_Model):
        def be_ready(self):
            raise RuntimeError("no such model")

    start(Broken())
    until(lambda: MadePictures().with_moments() == {_sha(library / "film.mp4")})
    assert not Letters().how_many_pictures()


def test_a_photo_that_cannot_be_read_now_holds_up_no_other_and_is_tried_again_next_time(library, start):
    """Catches: for want of memory on one day a photo counts as one without letters for ever."""
    def say(image):
        if max(image.size) == 960:
            raise ValueError("no such picture")
        return "read"

    _done(start(_Model(say)))
    assert _sha(library / "sign.jpg") not in Letters().how_many_pictures()
    assert len(Letters().all()) == len(Library().pictures_wanted()) - 1

    _done(start(_Model()))
    assert Letters().all()[_sha(library / "sign.jpg")] == "960 wide"


def test_the_letters_of_a_deleted_photo_go_and_the_others_stay(library, start):
    _done(start(_Model()))
    before, gone = Letters().how_many_pictures(), _sha(library / "sign.jpg")

    Library().keep([], gone=[str(library / "sign.jpg")])
    _done(start(_Model()))

    assert Letters().how_many_pictures().keys() == before.keys() - {gone}
