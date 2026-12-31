"""The files that a scan could not read: the result says so, and nothing can happen to them.

What can go wrong for the user: a broken photo that nobody mentions, one that is offered or
counted as space to free, and a number about a list that says nothing about them.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3

from fastapi.testclient import TestClient
import pytest

from app.web.main import create_app
from core.app_service import cleaning
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.scan_runner import run_pipeline
from infrastructure.read_files import ReadFiles
from infrastructure.unreadable_files import DAMAGED, NOT_READ, Unreadable, count_unreadable, read_unreadable, write_unreadable
from scanner import hasher
from tests.test_other_shot import _photo
from tests.test_scan_runner import _SpyBus


@pytest.fixture(autouse=True)
def _app_data(tmp_path_factory, monkeypatch) -> None:
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path_factory.mktemp("data")))


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(), base_url="http://127.0.0.1") as one:
        yield one


@pytest.fixture
def photos(tmp_path) -> Path:
    """Two equal photos, one cut off in the middle, one of zeros only, one that is a text."""
    folder = tmp_path / "photos"
    (folder / "trip").mkdir(parents=True)
    _photo(folder / "a.jpg", 1)
    shutil.copy(folder / "a.jpg", folder / "b.jpg")
    whole = (folder / "a.jpg").read_bytes()
    (folder / "trip" / "cut off.jpg").write_bytes(whole[: len(whole) // 2])
    (folder / "trip" / "zeros.jpg").write_bytes(bytes(5000))
    (folder / "notes.jpg").write_text("not a picture at all")
    return folder


BROKEN = ["notes.jpg", "trip/cut off.jpg", "trip/zeros.jpg"]


def _scan(folder: Path, *more: Path, known: ReadFiles | None = None) -> str:
    out = folder.parent / "list.sqlite"
    sources = {f"src {at}": source for at, source in enumerate((folder, *more))}
    bus = _SpyBus()
    run_pipeline(
        ScanConfig(sources=sources, output_path=out, auto_select_enabled=True, auto_select_aggressive_delete=True),
        _CancelToken(), bus, known_files=known,
    )
    assert bus.finished_paths, bus.failed_msgs
    return str(out)


def _names(client: TestClient, folder: Path, list_path: str) -> dict[str, str]:
    """What the page shows: first the number, and the names when it asks for them."""
    found = client.get("/api/cleaning", params={"list_path": list_path, "part": "first"}).json()["found"]
    files = client.get("/api/cleaning/unreadable", params={"list_path": list_path}).json()["files"]
    assert found["unreadable"] == len(files)
    return {Path(file["path"]).relative_to(folder).as_posix(): file["why"] for file in files}


def test_the_result_names_each_broken_file_and_offers_none_of_them(client, photos):
    out = _scan(photos)

    assert _names(client, photos, out) == dict.fromkeys(BROKEN, DAMAGED)
    found = client.get("/api/cleaning", params={"list_path": out}).json()["found"]
    assert found["looked_at"] == 2, "a file that was not compared is not among those looked at"
    assert {Path(pair[side]["path"]).name for pair in found["pairs"] for side in ("copy", "stays")} == {"a.jpg", "b.jpg"}


def test_a_broken_file_cannot_be_chosen_or_cleared_even_when_it_is_asked_for(client, photos):
    out = _scan(photos)
    client.get("/api/cleaning", params={"list_path": out})
    broken = str(photos / "notes.jpg")

    keep = client.post("/api/cleaning/keep", json={"list_path": out, "path": broken, "keep": True})
    assert keep.status_code == 404
    with pytest.raises(ValueError, match="list_changed"):
        cleaning.clear(out, [str(photos)], cleaning.Progress(out, 1), [broken], ())
    assert all((photos / name).exists() for name in BROKEN)


def test_a_result_with_nothing_to_clear_names_them_too(client, photos):
    (photos / "b.jpg").unlink()
    out = _scan(photos)
    assert client.get("/api/cleaning", params={"list_path": out}).json()["found"]["pairs"] == []
    assert set(_names(client, photos, out)) == set(BROKEN)


def test_a_folder_in_which_no_file_can_be_read_has_a_result(client, photos):
    for name in ("a.jpg", "b.jpg"):
        (photos / name).unlink()
    out = _scan(photos)
    assert set(_names(client, photos, out)) == set(BROKEN)


def test_a_new_scan_forgets_what_was_repaired_or_removed_and_keeps_the_rest(client, photos):
    """With the memory of earlier scans, which reads only what has changed."""
    known = ReadFiles("this version")
    _scan(photos, known=known)
    assert set(_names(client, photos, _scan(photos, known=known))) == set(BROKEN), "nothing has changed"

    _photo(photos / "trip" / "cut off.jpg", 2, seconds=500)
    (photos / "notes.jpg").unlink()
    out = _scan(photos, known=known)

    assert set(_names(client, photos, out)) == {"trip/zeros.jpg"}
    assert client.get("/api/cleaning", params={"list_path": out}).json()["found"]["looked_at"] == 3


def test_when_all_can_be_read_the_number_is_known_to_be_zero(client, photos):
    for name in BROKEN:
        (photos / name).unlink()
    assert _names(client, photos, _scan(photos)) == {}


def test_a_list_from_before_says_that_it_does_not_know(client, photos):
    """Catches: a list that never wrote them down says "0 files", as if all had been read."""
    out = _scan(photos)
    with closing(sqlite3.connect(out)) as conn:
        conn.execute("DROP TABLE unreadable_files")
        conn.commit()
    for part in ("first", "question"):
        found = client.get("/api/cleaning", params={"list_path": out, "part": part}).json()["found"]
        assert found["unreadable"] is None
        assert found["looked_at"] == 2 and len(found["pairs"]) == 1, "all else is as before"
    assert client.get("/api/cleaning/unreadable", params={"list_path": out}).json() == {"files": []}


def test_the_second_name_of_a_file_is_not_an_unreadable_one(client, photos):
    os.link(photos / "a.jpg", photos / "trip" / "second name.jpg")
    out = _scan(photos)
    assert set(_names(client, photos, out)) == set(BROKEN)


def test_a_file_in_two_searched_places_counts_once(client, photos):
    out = _scan(photos, photos / "trip")
    assert set(_names(client, photos, out)) == set(BROKEN)


def test_a_file_that_nobody_may_open_is_not_called_damaged(client, photos, monkeypatch):
    real = hasher._stamped

    def locked(record, handle):
        if record.path.name == "a.jpg":
            raise PermissionError("in use")
        return real(record, handle)

    monkeypatch.setattr(hasher, "_stamped", locked)
    assert _names(client, photos, _scan(photos))["a.jpg"] == NOT_READ


def test_thousands_are_read_in_order_and_a_broken_name_does_not_cost_the_list(tmp_path):
    files = [Unreadable(f"/p/{at % 7}/IMG_{at:05}.jpg", DAMAGED) for at in range(20_000)]
    with closing(sqlite3.connect(tmp_path / "list.sqlite")) as conn:
        assert (count_unreadable(conn), read_unreadable(conn)) == (None, [])
        write_unreadable(conn, [*files, Unreadable("/p/\ud83d.jpg", NOT_READ)])
        assert count_unreadable(conn) == 20_001
        found = read_unreadable(conn)
    assert found[0] == ("/p/0/IMG_00000.jpg", DAMAGED)
    assert found[-1] == ("/p/?.jpg", NOT_READ)


def test_the_names_of_a_list_that_was_not_opened_are_refused(client, photos):
    """Catches: any list on the disk tells its file names to whoever asks."""
    answer = client.get("/api/cleaning/unreadable", params={"list_path": _scan(photos)})
    assert answer.status_code == 403


def test_a_list_in_use_says_so(client, photos, monkeypatch):
    out = _scan(photos)
    client.get("/api/cleaning", params={"list_path": out})
    monkeypatch.setattr(cleaning, "open_to_read", lambda path: (_ for _ in ()).throw(OSError("the disk is away")))
    answer = client.get("/api/cleaning/unreadable", params={"list_path": out})
    assert (answer.status_code, answer.json()["detail"]["code"]) == (503, "list_unreadable")
