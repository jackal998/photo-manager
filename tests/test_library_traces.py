"""Looking at the photos for the search, in the background: real scans of made-up photos, a tiny model, no network."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import sqlite3
import threading
import time

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from app.web.main import create_app
from app.web.registry import registry
from core.app_service import library_traces
from core.app_service.library_pictures import FULL, PAUSED, READY, WAITING
from core.app_service.library_traces import COLOURS, TraceMaker, colour_shares, parts_of
from infrastructure import made_file, model_files
from infrastructure.app_data import app_data_root
from infrastructure.letters import Letters
from infrastructure.library import Library
from infrastructure.made_pictures import Made, MadePictures
from infrastructure.model_files import LETTERS_FIND, PICTURES, ModelFiles
from infrastructure.search_model import SearchModel
from infrastructure.traces import PARTS, WHOLE, Trace, Traces
from tests.test_library import _app_data, _numbers, _photo, _scan, photos  # noqa: F401 - fixtures
from tests.test_search_model import _model  # noqa: F401 - fixture
from tests.waits import until as _until


class _Here(ModelFiles):
    """Files that are as they should be, though they are tiny."""

    def has(self, file):
        return self.path(file).exists()


class _Counting(SearchModel):
    """Notes how many pictures it is shown, and can be held."""

    def __init__(self, files):
        super().__init__(files, threads=1)
        self.seen = 0
        self.may_go_on = threading.Semaphore(10**6)

    def pictures(self, images):
        self.may_go_on.acquire()
        self.seen += len(images)
        return super().pictures(images)


@pytest.fixture
def start(model, tmp_path):
    """Starts a maker over the library, as the app does."""
    made = []

    def _start(is_busy=lambda: False, seen=None, **others) -> TraceMaker:
        files = _Here(tmp_path)
        made.append(TraceMaker(Library(), MadePictures(), Traces("tiny"), files, seen or _Counting(files), is_busy, **others))
        made[-1].look_again()
        return made[-1]

    yield _start
    for one in made:
        one.end()


def _ready(maker: TraceMaker) -> dict:
    _until(lambda: maker.status()["state"] == READY)
    return maker.status()


def _picture(seed: int) -> bytes:
    out = io.BytesIO()
    Image.fromarray(np.random.default_rng(seed).integers(0, 255, (30, 40, 3), np.uint8)).save(out, "JPEG")
    return out.getvalue()


def test_each_photo_is_looked_at_as_a_whole_and_at_its_parts(photos, start, tmp_path):  # noqa: F811
    _scan(photos)

    status = _ready(start())

    pictures = MadePictures()
    assert status["all"] == status["whole"] == status["parts"] == len(pictures.sizes()) >= 2
    for trace in Traces("tiny").all():
        image = Image.open(io.BytesIO(pictures.get(trace.sha256))).convert("RGB")
        alone = SearchModel(_Here(tmp_path)).pictures([image, *parts_of(image)])
        np.testing.assert_allclose(trace.vectors, alone, atol=1e-3)
        np.testing.assert_allclose(trace.colours, colour_shares(image), atol=1e-3)
        assert trace.look == PARTS


def test_it_goes_on_after_a_restart_where_it_was(photos, start, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library_traces, "_TOGETHER", 1)
    _scan(photos)
    count = len(MadePictures().sizes())
    first = _Counting(_Here(tmp_path))
    first.may_go_on = threading.Semaphore(1)
    maker = start(seen=first)
    _until(lambda: maker.status()["whole"] == 1)
    threading.Timer(0.1, first.may_go_on.release, (50,)).start()
    maker.end()

    left = count - sum(1 for look in Traces("tiny").looks().values() if look >= WHOLE)
    assert left < count
    second = _Counting(_Here(tmp_path))
    looks = Traces("tiny").looks()
    _ready(start(seen=second))
    assert second.seen == sum({0: 6, WHOLE: 5, PARTS: 0}[looks.get(one, 0)] for one in MadePictures().sizes())


def test_it_waits_while_it_is_paused_or_something_else_is_going_on(photos, start):  # noqa: F811
    _scan(photos)
    busy = [True]
    maker = start(is_busy=lambda: busy[0])
    _until(lambda: maker.status()["state"] == WAITING)
    maker.pause(True)
    busy[0] = False
    time.sleep(0.2)
    assert maker.status()["state"] == PAUSED
    assert Traces("tiny").looks() == {}

    maker.pause(False)
    status = _ready(maker)
    assert status["parts"] == status["all"] > 0


def test_a_pause_in_the_middle_leaves_nothing_out_and_gives_the_memory_back(photos, start, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library_traces, "AT_ONCE", 1)
    _scan(photos)
    may_begin = threading.Event()

    class Model(_Counting):
        def pictures(self, images):
            may_begin.wait(10)
            if self.seen == 0:
                maker.pause(True)
            return super().pictures(images)

    model = Model(_Here(tmp_path))
    maker = start(seen=model)
    may_begin.set()
    _until(lambda: maker.status()["state"] == PAUSED and maker.status()["whole"] == 1 and model._pictures is None)
    maker.pause(False)

    status = _ready(maker)
    assert status["whole"] == status["parts"] == status["all"] == len(MadePictures().sizes()) > 1


def test_new_photos_come_before_the_parts_of_the_old_ones(photos, start, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library_traces, "_TOGETHER", 1)
    monkeypatch.setattr(library_traces, "AT_ONCE", 1)
    _scan(photos)
    before = MadePictures().sizes()
    model = _Counting(_Here(tmp_path))
    model.may_go_on = threading.Semaphore(len(before))
    maker = start(seen=model)
    _until(lambda: maker.status()["whole"] == len(before))

    _photo(photos / "new.jpg", 8, second=8)
    _scan(photos)
    maker.look_again()
    model.may_go_on.release(5 + 1)  # the parts of the one it is at, and the new one
    new = (MadePictures().sizes().keys() - before.keys()).pop()
    _until(lambda: Traces("tiny").looks().get(new) == WHOLE)
    model.may_go_on.release(10**6)
    _ready(maker)


def test_the_parts_wait_for_what_brings_more_but_the_photos_as_a_whole_do_not(photos, start, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library_traces, "_STAND_BACK_S", 0.01)
    _scan(photos)
    first = [True]
    maker = start(others_first=lambda: first[0])
    _until(lambda: maker.has_seen_all() and maker.status()["state"] == WAITING)
    assert set(Traces("tiny").looks().values()) == {WHOLE}

    first[0] = False
    _ready(maker)
    assert set(Traces("tiny").looks().values()) == {PARTS}


def test_it_is_told_once_that_all_can_be_found_and_again_after_new_photos(photos, start):  # noqa: F811
    """Catches: the letters are never read, or a picture that cannot be looked at makes two threads wake each other without end."""
    library = _scan(photos)
    bad = library.files_of(_numbers(library)["one.jpg"])[0]
    MadePictures().keep([Made(bad, _picture(1))])
    with MadePictures()._open() as db, db:
        db.execute("UPDATE picture SET jpeg = ? WHERE sha256 = ?", (b"no picture", bad))
    told = []

    def tell() -> None:
        told.append(maker.has_seen_all())
        maker.look_again()  # what the other one does when it is told

    maker = start(tell=lambda: tell())
    _ready(maker)
    time.sleep(0.2)
    assert told == [True]

    interrupt = [True, True]
    maker._is_busy = lambda: bool(interrupt and interrupt.pop() and maker.look_again())  # at the start of a round, which then ends at once
    maker.look_again()
    _until(lambda: not interrupt and maker.status()["state"] == READY)
    time.sleep(0.2)
    assert told == [True]
    maker._is_busy = lambda: False

    _photo(photos / "new.jpg", 8, second=8)
    _scan(photos)
    maker.look_again()
    _until(lambda: len(told) == 2)
    assert maker.has_seen_all()


def test_a_video_is_known_by_its_moments_once_they_are_there(photos, start, tmp_path):  # noqa: F811
    """Catches: a film is known by its first picture only, which is often black or shows the floor."""
    (photos / "film.mp4").write_bytes(b"a film")
    _scan(photos)
    sha256, pictures = hashlib.sha256(b"a film").hexdigest(), MadePictures()
    pictures.keep([Made(sha256, _picture(1))])

    maker = start()
    status = _ready(maker)
    assert (status["whole"], status["parts"]) == (status["all"], status["all"] - 1)
    assert Traces("tiny").looks()[sha256] == WHOLE

    moments = [_picture(seed) for seed in (2, 3, 4)]
    pictures.keep_moments(sha256, moments)
    maker.look_again()
    _until(lambda: maker.status()["parts"] == status["all"])
    found = next(trace for trace in Traces("tiny").all() if trace.sha256 == sha256)
    images = [Image.open(io.BytesIO(one)).convert("RGB") for one in moments]
    np.testing.assert_allclose(found.vectors, SearchModel(_Here(tmp_path)).pictures(images), atol=1e-3)
    np.testing.assert_allclose(found.colours, np.mean([colour_shares(one) for one in images], axis=0), atol=1e-3)


def test_moments_that_come_on_another_day_reach_the_trace(photos, start):  # noqa: F811
    (photos / "film.mp4").write_bytes(b"a film")
    _scan(photos)
    sha256, pictures = hashlib.sha256(b"a film").hexdigest(), MadePictures()
    pictures.keep([Made(sha256, _picture(1))])
    maker, seen = start(), []
    for moments in ([], [_picture(2), b"", _picture(4)], [_picture(2), _picture(3), _picture(4)]):
        pictures.keep_moments(sha256, moments)
        rows = max(1, sum(map(bool, moments)))
        maker.look_again()
        _until(lambda rows=rows: Traces("tiny").how_many_vectors([sha256]) == {sha256: rows})
        status = _ready(maker)
        seen.append(status["parts"] == status["all"])
    assert seen == [True, True, True]


def test_the_traces_of_a_deleted_photo_go_and_the_others_stay(photos, start):  # noqa: F811
    library = _scan(photos)
    _ready(start())
    before = Traces("tiny").looks()
    gone = library.files_of(_numbers(library)["one.jpg"])[0]

    for path in [file.path for file in library.files_of(_numbers(library)["one.jpg"])[1]]:
        library.keep([], gone=[path])
    _ready(start())

    assert Traces("tiny").looks().keys() == before.keys() - {gone}


def test_the_traces_of_another_model_are_not_used(photos, start):  # noqa: F811
    _scan(photos)
    _ready(start())
    assert Traces("tiny").looks()
    assert Traces("other").looks() == {}


def test_a_small_picture_that_cannot_be_opened_does_not_hold_up_the_others(photos, start):  # noqa: F811
    library = _scan(photos)
    sha256, _ = library.files_of(_numbers(library)["one.jpg"])
    MadePictures().keep([Made(sha256, _picture(1))])
    with closing(sqlite3.connect(library.folder / "pictures.sqlite")) as db, db:
        db.execute("UPDATE picture SET jpeg = x'ffd8ff' WHERE sha256 = ?", (sha256,))

    status = _ready(start())

    # It is not waited for: the page would say for ever that one photo is still to come.
    assert status["whole"] == status["parts"] == status["all"] == len(MadePictures().sizes()) - 1 > 0
    assert sha256 not in Traces("tiny").looks()


def test_the_newest_photos_can_be_found_first(photos, start, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library_traces, "AT_ONCE", 1)
    for day in range(1, 6):
        _photo(photos / f"{day}.jpg", day, second=day)
    library = _scan(photos)
    seen = []

    class Model(_Counting):
        def pictures(self, images):
            seen.append(images[0].tobytes())
            return super().pictures(images)

    _ready(start(seen=Model(_Here(tmp_path))))
    pictures = MadePictures()
    newest_first = list(dict.fromkeys(sha256 for _, sha256 in library.pictures_wanted()))
    assert seen[:len(newest_first)] == [Image.open(io.BytesIO(pictures.get(one))).convert("RGB").tobytes() for one in newest_first]


def test_a_model_that_cannot_be_loaded_is_not_taken_for_bad_pictures(photos, start, tmp_path):  # noqa: F811
    _scan(photos)
    right = (tmp_path / PICTURES.name).read_bytes()
    (tmp_path / PICTURES.name).write_bytes(bytes(len(right)))
    maker = start()
    _until(lambda: maker.status()["state"] == WAITING and maker.status()["all"] > 0)
    assert maker.status()["whole"] == 0

    (tmp_path / PICTURES.name).write_bytes(right)
    maker.look_again()
    assert _ready(maker)["whole"] > 0


def test_the_disk_is_not_filled_and_when_there_is_room_it_goes_on(photos, start, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library_traces, "_LOOK_AGAIN_S", 0.05)
    _scan(photos)
    monkeypatch.setattr(made_file, "ROOM_LEFT", 2**62)
    maker = start()
    _until(lambda: maker.status()["state"] == FULL)
    assert Traces("tiny").looks() == {}

    monkeypatch.setattr(made_file, "ROOM_LEFT", 0)
    assert _ready(maker)["whole"] > 0


@pytest.mark.parametrize("damage", [lambda file: file.unlink(), lambda file: file.write_bytes(b"no file of SQLite" * 500)])
def test_traces_that_are_lost_after_the_work_was_done_are_made_again(photos, start, damage):  # noqa: F811
    library = _scan(photos)
    maker = start()
    count = _ready(maker)["all"]
    damage(library.folder / "traces.sqlite")
    _until(lambda: maker.status()["state"] == READY and not Traces("tiny").is_empty() and len(Traces("tiny").looks()) == count)


def test_a_damaged_file_that_is_still_open_elsewhere_is_no_error_for_the_page(photos, start, monkeypatch):  # noqa: F811
    """Catches: on Windows the page gets a 500 once, because the file cannot be thrown away at that moment."""
    _scan(photos)
    maker = start()
    count = _ready(maker)["all"]
    asked = []

    def is_empty(_self) -> bool:
        asked.append(1)
        if len(asked) == 1:
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return False

    monkeypatch.setattr(Traces, "is_empty", is_empty)
    maker.status()
    assert _ready(maker)["whole"] == count


def test_nothing_is_left_running_when_the_app_closes(photos, start, tmp_path):  # noqa: F811
    _scan(photos)
    model = _Counting(_Here(tmp_path))
    maker = start(seen=model)
    _until(lambda: model.seen > 0)
    maker.end()
    assert not [thread for thread in threading.enumerate() if thread.name in ("trace", "traces")]


def test_a_damaged_file_is_made_again(photos, start):  # noqa: F811
    library = _scan(photos)
    (library.folder / "traces.sqlite").write_bytes(b"no file of SQLite" * 500)
    maker = start()
    _until(lambda: maker.status()["state"] == WAITING)
    maker.look_again()
    assert _ready(maker)["all"] == len(Traces("tiny").looks())


@pytest.mark.parametrize(("rgb", "name"), [((200, 30, 30), "red"), ((40, 90, 200), "blue"), ((120, 75, 35), "brown"), ((250, 250, 250), "white")])
def test_the_colours_have_the_names_that_people_give_them(rgb, name):
    half = Image.new("RGB", (100, 100), (10, 10, 10))
    half.paste(rgb, (0, 0, 100, 50))
    shares = dict(zip(COLOURS, colour_shares(half), strict=True))
    assert shares[name] == shares["black"] == 0.5


def test_traces_come_back_as_they_were_kept():
    vectors = np.random.default_rng(1).normal(size=(6, 768)).astype(np.float16)
    traces = Traces("tiny")
    traces.looks()
    traces.keep([Trace("a", PARTS, np.ones(12), vectors), Trace("b", WHOLE, np.zeros(12), vectors[:1])])

    found = {one.sha256: one for one in traces.all()}
    np.testing.assert_array_equal(found["a"].vectors, vectors)
    np.testing.assert_array_equal(found["b"].vectors, vectors[:1])
    assert traces.whole_of("a") is None


# --- What the page asks ---------------------------------------------------------------------


@pytest.fixture
def page(tmp_path, monkeypatch, _app_data):  # noqa: F811
    """Starts the app. Nothing can be fetched: nobody listens at that address."""
    nobody = [PICTURES._replace(source="http://127.0.0.1:9/")]
    monkeypatch.setattr(model_files.ModelFiles.__init__, "__defaults__", (None, nobody, lambda: None))
    monkeypatch.setattr("core.app_service.search.LETTERS", [LETTERS_FIND._replace(source="http://127.0.0.1:9/")])
    monkeypatch.setattr(model_files, "_TRY_AGAIN_S", ())
    return lambda: TestClient(create_app(frontend_dist=tmp_path / "none"))


def test_nothing_is_fetched_until_the_user_wants_it_and_then_it_goes_on_by_itself(page):
    with page() as client:
        state = client.get("/api/search/state").json()
        assert (state["on"], state["model"]["state"]) == (False, "missing")
        assert client.post("/api/search/pause/false").json()["model"]["state"] == "missing"

        assert client.post("/api/search/start").json()["on"] is True
        _until(lambda: client.get("/api/search/state").json()["model"]["state"] == "offline")

    with page() as client:
        assert client.get("/api/search/state").json()["on"] is True
        _until(lambda: client.get("/api/search/state").json()["model"]["state"] == "offline")
        assert client.post("/api/search/pause/true").json()["paused"] is True


def test_the_app_looks_at_new_photos_by_itself_but_not_during_a_scan(model, photos, page, monkeypatch, tmp_path):  # noqa: F811
    there = app_data_root() / "search-model"
    there.mkdir(parents=True)
    (there / PICTURES.name).write_bytes((tmp_path / PICTURES.name).read_bytes())
    monkeypatch.setattr(model_files.ModelFiles, "has", _Here.has)
    monkeypatch.setattr(library_traces, "_STAND_BACK_S", 0.01)
    _scan(photos)
    with page() as client:
        photos_now = lambda: client.get("/api/search/state").json()["photos"]  # noqa: E731
        _until(lambda: photos_now()["state"] == READY and photos_now()["whole"] > 0)
        before = photos_now()["whole"]

        scans = [1]
        monkeypatch.setattr(type(registry), "running_count", lambda self: scans[0])
        _photo(photos / "new.jpg", 8, second=8)
        _scan(photos)
        client.app.state.picture_maker.look_again()
        time.sleep(0.2)
        assert photos_now()["whole"] == before

        scans[0] = 0
        _until(lambda: photos_now()["state"] == READY and photos_now()["whole"] == before + 1)

        client.post("/api/search/pause/true")
        _photo(photos / "newer.jpg", 9, second=9)
        _scan(photos)
        client.app.state.picture_maker.look_again()
        _until(lambda: client.app.state.picture_maker.status()["state"] == READY)
        time.sleep(0.2)
        assert photos_now()["whole"] == before + 1

        client.post("/api/search/start")
        _until(lambda: photos_now()["whole"] == before + 2)
    assert not [thread for thread in threading.enumerate() if thread.name in ("trace", "traces")]


def test_no_video_is_read_unless_the_search_is_on_and_not_paused(model, photos, page, monkeypatch, tmp_path):  # noqa: F811
    """Catches: who does not search has all videos read, or a pause does not stop that."""
    asked = []
    monkeypatch.setattr("infrastructure.transcode_service.TranscodeService.moments", lambda _self, path, *_: asked.append(path) or [_picture(3)])
    monkeypatch.setattr(model_files.ModelFiles, "has", _Here.has)
    (photos / "film.mp4").write_bytes(b"a film")
    _scan(photos)
    with page() as client:
        maker = client.app.state.picture_maker

        def is_done() -> bool:
            maker.look_again()
            time.sleep(0.05)
            return maker.status()["state"] == READY
        _until(is_done)
        assert asked == []
        there = app_data_root() / "search-model"
        there.mkdir(parents=True)
        (there / PICTURES.name).write_bytes((tmp_path / PICTURES.name).read_bytes())
        client.post("/api/search/pause/true")
        _until(is_done)
        assert asked == []
        client.post("/api/search/pause/false")
        _until(lambda: asked == [str(photos / "film.mp4")])


def test_in_the_app_the_parts_wait_for_the_moments_of_videos(model, photos, page, monkeypatch, tmp_path):  # noqa: F811
    """Catches: the parts take every core, and ffmpeg, which stands back behind everything, gets none for hours."""
    go_on = threading.Event()
    monkeypatch.setattr("infrastructure.transcode_service.TranscodeService.moments", lambda *_: go_on.wait(30) and [_picture(3)])
    monkeypatch.setattr(model_files.ModelFiles, "has", _Here.has)
    monkeypatch.setattr(library_traces, "_TOGETHER", 1)
    monkeypatch.setattr(library_traces, "_STAND_BACK_S", 0.01)
    (photos / "film.mp4").write_bytes(b"a film")
    _scan(photos)
    there = app_data_root() / "search-model"
    with page() as client:
        maker = client.app.state.picture_maker
        _until(lambda: maker.status()["state"] == READY)
        there.mkdir(parents=True)
        (there / PICTURES.name).write_bytes((tmp_path / PICTURES.name).read_bytes())
        maker.look_again()
        _until(maker.is_at_extras)
        client.post("/api/search/start")
        photos_now = lambda: client.get("/api/search/state").json()["photos"]  # noqa: E731
        _until(lambda: photos_now()["whole"] == photos_now()["all"] > 0)
        time.sleep(0.3)
        assert photos_now()["parts"] == 0
        go_on.set()
        _until(lambda: photos_now()["state"] == READY)
        assert photos_now()["parts"] == photos_now()["all"]


def test_letter_files_that_did_not_come_are_asked_for_again_after_the_next_scan(page, photos, monkeypatch):  # noqa: F811
    """Catches: who had no network on the first day never finds a photo by its letters, and is not told."""
    asked = []
    monkeypatch.setattr(model_files.ModelFiles, "_fetch", lambda _self, file, _stop: asked.append(file) and False)
    _scan(photos)
    with page() as client:
        client.post("/api/search/start")
        _until(lambda: LETTERS_FIND.name in [file.name for file in asked])
        _until(lambda: client.app.state.picture_maker.status()["state"] == READY)
        asked.clear()
        client.app.state.picture_maker.look_again()  # as the end of a scan does
        _until(lambda: LETTERS_FIND.name in [file.name for file in asked])


def test_the_app_reads_letters_once_all_photos_can_be_found_and_not_in_a_pause(model, photos, page, monkeypatch, tmp_path):  # noqa: F811
    """Catches: nobody starts it when the model for it arrives last, or it goes on in a pause."""
    seen = []
    monkeypatch.setattr("infrastructure.letter_model.LetterModel.be_ready", lambda _self: None)
    monkeypatch.setattr("infrastructure.letter_model.LetterModel.read", lambda _self, image, _wanted: seen.append(image.size) or ["read"])
    monkeypatch.setattr(model_files.ModelFiles, "has", _Here.has)
    there = app_data_root() / "search-model"
    there.mkdir(parents=True)
    (there / PICTURES.name).write_bytes((tmp_path / PICTURES.name).read_bytes())
    _scan(photos)
    with page() as client:
        _until(lambda: client.get("/api/search/state").json()["photos"]["state"] == READY)
        assert seen == [] and client.get("/api/search/state").json()["model"]["state"] == "ready"

        (there / LETTERS_FIND.name).write_bytes(b"the model")
        client.post("/api/search/pause/true")
        client.app.state.picture_maker.look_again()
        time.sleep(0.2)
        assert seen == []

        client.post("/api/search/pause/false")
        _until(lambda: len(Letters().all()) == len(Library().pictures_wanted()))


def test_a_page_from_elsewhere_cannot_start_it(page):
    with page() as client:
        assert client.post("/api/search/start", headers={"Origin": "https://elsewhere.example"}).status_code == 403
        assert client.get("/api/search/state", headers={"Host": "elsewhere.example"}).status_code == 403
        assert client.get("/api/search/state").json()["on"] is False
