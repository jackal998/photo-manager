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
from core.app_service import library_traces
from core.app_service.library_pictures import FULL, PAUSED, READY, WAITING
from core.app_service.library_traces import COLOURS, TraceMaker, colour_shares, parts_of
from infrastructure import made_file, model_files
from infrastructure.library import Library
from infrastructure.made_pictures import Made, MadePictures
from infrastructure.model_files import PICTURES, ModelFiles
from infrastructure.search_model import SearchModel
from infrastructure.traces import PARTS, WHOLE, Trace, Traces
from tests.test_library import _app_data, _numbers, _photo, _scan, photos  # noqa: F401 - fixtures
from tests.test_search_model import _model  # noqa: F401 - fixture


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

    def _start(is_busy=lambda: False, seen=None) -> TraceMaker:
        files = _Here(tmp_path)
        made.append(TraceMaker(Library(), MadePictures(), Traces("tiny"), files, seen or _Counting(files), is_busy))
        made[-1].look_again()
        return made[-1]

    yield _start
    for one in made:
        one.end()


def _until(is_so) -> None:
    end = time.monotonic() + 15
    while not is_so():
        assert time.monotonic() < end, "it did not come to that"
        time.sleep(0.01)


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


def test_a_pause_in_the_middle_leaves_nothing_out(photos, start, tmp_path):  # noqa: F811
    _scan(photos)
    model = _Counting(_Here(tmp_path))
    model.may_go_on = threading.Semaphore(1)
    maker = start(seen=model)
    _until(lambda: model.seen == 1)
    maker.pause(True)
    model.may_go_on.release(10**6)
    _until(lambda: maker.status()["state"] == PAUSED and 1 <= maker.status()["whole"])
    time.sleep(0.1)
    maker.pause(False)

    status = _ready(maker)
    assert status["whole"] == status["parts"] == status["all"]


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

    assert status["whole"] == status["all"] - 1 > 0
    assert sha256 not in Traces("tiny").looks()


def test_the_disk_is_not_filled(photos, start, monkeypatch):  # noqa: F811
    _scan(photos)
    monkeypatch.setattr(made_file, "ROOM_LEFT", 2**62)
    maker = start()
    _until(lambda: maker.status()["state"] == FULL)
    assert Traces("tiny").looks() == {}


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
    monkeypatch.setattr(model_files.ModelFiles.__init__, "__defaults__", (None, nobody))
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


def test_a_page_from_elsewhere_cannot_start_it(page):
    with page() as client:
        assert client.post("/api/search/start", headers={"Origin": "https://elsewhere.example"}).status_code == 403
        assert client.get("/api/search/state", headers={"Host": "elsewhere.example"}).status_code == 403
        assert client.get("/api/search/state").json()["on"] is False
