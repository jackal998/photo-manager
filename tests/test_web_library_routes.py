"""/api/library: the photos by day, and one photo by its number. Real scans of made-up photos."""
from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.web.main import create_app
from app.web.routes import execute
from core.app_service.library_fill import take_out_deleted
from infrastructure.library import Library, SeenFile
from infrastructure.made_pictures import MadePictures
from tests.test_library import _app_data, _numbers, _photo, _scan, photos  # noqa: F401 - fixtures


@pytest.fixture
def client(photos, tmp_path):  # noqa: F811
    _photo(photos / "no date.jpg", 7, second=None)
    with TestClient(create_app(frontend_dist=tmp_path / "none")) as one:
        yield one


def _size(jpeg: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(jpeg)) as image:
        return image.size


def test_before_the_first_scan_there_is_nothing_and_no_file_is_made(client, tmp_path):
    assert client.get("/api/library/photos").json() == {"changes": 0, "days": [], "undated": []}
    assert client.get("/api/library/state").json()["changes"] == 0
    assert client.get("/api/library/away").json() == {"away": []}
    assert not (tmp_path / "app" / "library").exists()


def test_photos_come_by_day_the_newest_first_and_those_without_a_date_apart(client, photos):  # noqa: F811
    numbers = _numbers(_scan(photos))
    library = Library()
    library.keep([SeenFile("/old.jpg", 1, 1, "old", None, "photo", "1999-12-31T23:59:59", 300, 400),
                  SeenFile("/film.mp4", 1, 1, "film", None, "video", "2024-05-05T09:00:00", 1600, 900)])

    answer = client.get("/api/library/photos").json()

    days = {day: [one[0] for one in rows] for day, rows in answer["days"]}
    assert list(days) == ["2024-05-05", "1999-12-31"]
    assert days["2024-05-05"][:2] == [numbers["two.jpg"], numbers["one.jpg"]]
    assert [one[0] for one in answer["undated"]] == [numbers["no date.jpg"]]
    assert answer["days"][0][1][2][1:] == [178, "film", 1]
    assert answer["days"][1][1][0][1] == 75
    assert answer["changes"] == client.get("/api/library/state").json()["changes"]


def test_the_clip_of_a_live_photo_is_not_a_photo_of_its_own(client):
    Library().keep([SeenFile("/a.heic", 1, 1, "a", None, "photo", "2024-01-01T00:00:00", live="x"),
                    SeenFile("/a.mov", 1, 1, "b", None, "video", "2024-01-01T00:00:00", live="x"),
                    SeenFile("/left alone.mov", 1, 1, "c", None, "video", "2024-01-01T00:00:00", live="y")])

    [[_, rows]] = client.get("/api/library/photos").json()["days"]

    assert len(rows) == 2


def test_an_ordinary_video_is_shown_beside_live_photos():
    library = Library()
    library.keep([SeenFile("/a.heic", 1, 1, "a", None, "photo", "2024-01-01T00:00:00", live="x"),
                  SeenFile("/a.mov", 1, 1, "b", None, "video", "2024-01-01T00:00:00", live="x"),
                  SeenFile("/film.mp4", 1, 1, "c", None, "video", "2024-01-02T00:00:00")])

    assert [row[1] for row in library.timeline()[1]] == ["c", "a"]
    assert [sha256 for _, sha256 in library.pictures_wanted()] == ["c", "a"]
    assert library.count() == 2


def test_one_photo_small_large_and_where_it_is(client, photos):  # noqa: F811
    shutil.copy(photos / "one.jpg", photos / "trip" / "again.jpg")
    number = _numbers(_scan(photos))["one.jpg"]

    photo = client.get(f"/api/library/photo/{number}").json()

    assert photo["taken"] == "2024-05-05T10:00:01"
    assert [(Path(one["folder"]).name, one["name"]) for one in photo["files"]] == [
        ("photos", "one.jpg"), ("trip", "again.jpg")]
    assert _size(client.get(f"/api/library/photo/{number}/small").content) == (400, 300)
    assert _size(client.get(f"/api/library/photo/{number}/large?side=200").content) == (200, 150)


def test_a_file_that_is_still_there_is_named_first(client, photos):  # noqa: F811
    shutil.copy(photos / "one.jpg", photos / "trip" / "again.jpg")
    number = _numbers(_scan(photos))["one.jpg"]
    (photos / "one.jpg").rename(photos / "another name.jpg")

    assert [one["name"] for one in client.get(f"/api/library/photo/{number}").json()["files"]] == ["again.jpg", "one.jpg"]


def test_a_small_picture_that_the_page_asks_for_by_its_old_version_is_the_right_one(client, photos):  # noqa: F811
    number = _numbers(_scan(photos))["one.jpg"]
    client.get("/api/library/photos")
    before = client.get(f"/api/library/photo/{number}/small?v=").content
    _photo(photos / "one.jpg", 9, second=1)
    assert _numbers(_scan(photos))["one.jpg"] == number
    row = next(one for _, rows in client.get("/api/library/photos").json()["days"] for one in rows if one[0] == number)

    now = client.get(f"/api/library/photo/{number}/small?v={row[2]}").content

    assert now != before
    assert client.get(f"/api/library/photo/{number}/small?v=00000000").content == now


@pytest.mark.parametrize("size", ["small", "large"])
def test_the_browser_keeps_a_picture_only_when_it_is_the_one_of_its_address(client, photos, size):  # noqa: F811
    _photo(photos / "other.jpg", 8, second=8)
    numbers = _numbers(_scan(photos))
    MadePictures().forget_others(())
    days = client.get("/api/library/photos").json()["days"]
    versions = {row[0]: row[2] for _, rows in days for row in rows}

    def kept(name: str) -> bool:
        answer = client.get(f"/api/library/photo/{numbers[name]}/{size}?v={versions[numbers[name]]}")
        assert answer.status_code == 200
        assert ("max-age" in answer.headers["cache-control"]) != (answer.headers["cache-control"] == "no-store")
        return "max-age" in answer.headers["cache-control"]

    one, two = photos / "one.jpg", photos / "other.jpg"
    one.rename(photos / "aside")
    two.rename(one)
    (photos / "aside").rename(two)
    assert not kept("one.jpg") and not kept("other.jpg")  # each shows the other one now

    two.rename(photos / "aside")
    one.rename(two)
    (photos / "aside").rename(one)
    assert kept("one.jpg") and kept("other.jpg")
    other = client.get(f"/api/library/photo/{numbers['one.jpg']}/{size}?v=00000000")
    assert other.headers["cache-control"] == "no-store"


def test_while_the_drive_is_away_the_small_picture_is_there_and_the_page_can_say_so(client, photos):  # noqa: F811
    number = _numbers(_scan(photos))["one.jpg"]
    assert client.get(f"/api/library/photo/{number}/small").status_code == 200
    photos.rename(photos.with_name("unplugged"))

    assert client.get("/api/library/away").json() == {"away": [os.path.splitdrive(photos)[0]]}
    assert client.get(f"/api/library/photo/{number}/small").status_code == 200
    assert client.get(f"/api/library/photo/{number}/large").status_code == 503
    assert client.get(f"/api/library/photo/{number}/video").status_code == 503
    assert client.get(f"/api/library/photo/{number}").json()["files"]


def test_a_folder_that_the_user_moved_is_no_drive_that_is_away(client, photos, tmp_path):  # noqa: F811
    Library().keep([SeenFile(str(tmp_path / "before" / f"{i}.jpg"), 1, 1, str(i), None, "photo") for i in range(50)])
    _scan(photos)

    assert client.get("/api/library/away").json() == {"away": []}


def test_files_that_the_app_has_deleted_are_not_shown(client, photos, tmp_path):  # noqa: F811
    shutil.copy(photos / "one.jpg", photos / "trip" / "again.jpg")
    library = _scan(photos)
    number, before = _numbers(library)["one.jpg"], library.changes()
    (photos / "trip" / "again.jpg").unlink()

    take_out_deleted(library, [str(photos / "trip" / "again.jpg"), str(photos / "two.jpg"), "/not in the library.jpg"])

    assert [one["name"] for one in client.get(f"/api/library/photo/{number}").json()["files"]] == ["one.jpg"]
    assert library.changes() > before
    assert set(_numbers(library)) == {path.name for path in photos.rglob("*.jpg")}


def test_a_video_is_played_in_parts(client, tmp_path):
    video = tmp_path / "film.mp4"
    video.write_bytes(bytes(range(200)))
    library = Library()
    library.keep([SeenFile(str(video), 200, 1, "film", None, "video")])
    number = _numbers(library)["film.mp4"]

    part = client.get(f"/api/library/photo/{number}/video", headers={"Range": "bytes=10-19"})

    assert (part.status_code, part.content) == (206, bytes(range(10, 20)))


def test_the_folder_is_opened_on_the_file(client, photos, monkeypatch):  # noqa: F811
    number = _numbers(_scan(photos))["one.jpg"]
    opened = []
    monkeypatch.setattr(execute, "_is_windows", lambda: True)
    monkeypatch.setattr(execute, "_only_from_here", lambda request: None)
    monkeypatch.setattr(execute.subprocess, "Popen", opened.append)

    assert client.post(f"/api/library/photo/{number}/folder").status_code == 200
    assert opened == [["explorer", "/select,", str(photos / "one.jpg")]]


@pytest.mark.parametrize("what", ["photos", "state", "away", "photo/1", "photo/1/small", "photo/1/large", "photo/1/video"])
def test_a_page_of_somebody_else_gets_nothing(client, photos, what):  # noqa: F811
    _scan(photos)
    assert client.get(f"/api/library/{what}", headers={"Host": "photos.example"}).status_code == 403


@pytest.mark.parametrize("what", ["", "/small", "/large", "/video"])
def test_a_number_that_nobody_has(client, photos, what):  # noqa: F811
    _scan(photos)
    assert client.get(f"/api/library/photo/999{what}").status_code in (404, 503)


def test_the_user_can_pause_the_small_pictures_and_let_them_go_on(client, photos):  # noqa: F811
    def wait_for(state: str) -> None:
        until = time.monotonic() + 10
        while client.get("/api/library/state").json()["small"]["state"] != state:
            assert time.monotonic() < until
            time.sleep(0.01)

    client.post("/api/library/pause/true")
    _scan(photos)
    MadePictures().forget_others(())
    client.app.state.picture_maker.look_again()
    wait_for("paused")
    assert MadePictures().sizes() == {}

    client.post("/api/library/pause/false")
    wait_for("ready")
    assert len(MadePictures().sizes()) == 3
