"""A search from what was typed to the photos: a real scan of made-up photos, a tiny model, the app's own addresses."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.web.main import create_app
from core.app_service import search_find
from core.app_service.library_traces import COLOURS
from infrastructure.app_data import app_data_root
from infrastructure.library import Library
from infrastructure.model_files import PICTURES, SENTENCES, WORDS
from tests.test_library import _app_data, _photo, _scan  # noqa: F401 - fixture
from tests.test_library_traces import _until
from tests.test_search_model import _model  # noqa: F401 - fixture


@pytest.fixture
def client(model, tmp_path, monkeypatch):  # noqa: F811
    """The app after a scan, with the search switched on and every photo looked at."""
    folder = tmp_path / "photos"
    folder.mkdir()
    for seed, name in enumerate(("sea", "sea again", "dinner", "street"), 1):
        place = {"sea": (34, 135), "street": (25, 121)}.get(name)  # in Japan and in Taiwan
        _photo(folder / f"{name}.jpg", seed=seed, place=place)
        (folder / f"{name}.jpg").write_bytes((folder / f"{name}.jpg").read_bytes().replace(b"2024:05:05", b"202%d:05:05" % seed))
    _scan(folder)
    there = app_data_root() / "search-model"
    there.mkdir()
    for file in (PICTURES, WORDS, SENTENCES):
        (there / file.name).write_bytes((tmp_path / file.name).read_bytes())
    monkeypatch.setattr("infrastructure.model_files.ModelFiles.has", lambda self, file: self.path(file).exists())
    with TestClient(create_app(), base_url="http://127.0.0.1") as browser:
        _until(lambda: browser.get("/api/search/state").json()["photos"]["parts"] == 4)
        yield browser


def _find(client: TestClient, **question) -> dict:
    answer = client.post("/api/search/find", json=question)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _numbers() -> dict[str, int]:
    return {Path(paths[0]).stem: photo for photo, paths in Library().paths_of_all().items()}


def test_every_photo_is_in_the_answer_and_the_named_folder_comes_first(client: TestClient) -> None:
    number = _numbers()
    found = _find(client, said=["sea again"])

    assert sorted(photo for group in found["groups"] for photo in group) == sorted(number.values())
    assert found["groups"][0][0] == number["sea again"]
    assert (found["all"], found["left"], found["next"]) == (4, 4, 4)


def test_picked_photos_are_not_shown_again_and_their_days_are_told(client: TestClient) -> None:
    number = _numbers()
    found = _find(client, said=["red"], right=[[number["sea"]]], wrong=[[number["street"]]])

    shown = {photo for group in (*found["groups"], *found["around"]) for photo in group}
    assert number["sea"] not in shown and number["street"] not in shown
    assert len(found["days"]) == found["on_days"] == 1
    only = _find(client, said=["red"], days=found["days"])
    assert [photo for group in only["groups"] for photo in group] == [number["sea"]]


def test_a_time_is_kept_or_only_preferred(client: TestClient) -> None:
    taken = {photo.number: photo.taken for photo in Library().facts_of_all()}
    year = taken[_numbers()["sea"]][:4]

    strict, loose = _find(client, said=[year]), _find(client, said=[year], is_loose=True)
    assert {taken[photo][:4] for group in strict["groups"] for photo in group} == {year}
    assert strict["is_timed"] and loose["left"] == 4
    assert taken[loose["groups"][0][0]][:4] == year


def test_two_years_on_two_lines_bring_both_as_on_one(client: TestClient) -> None:
    both = [_find(client, said=said) for said in (["2021", "2022"], ["2021 2022"])]
    assert [found["left"] for found in both] == [2, 2]


def test_each_part_of_a_question_is_heard(client: TestClient) -> None:
    number = _numbers()

    def order(**question) -> list[int]:
        return [photo for group in _find(client, **question)["groups"] for photo in group]
    assert len({tuple(order(colour=colour)) for colour in COLOURS}) > 1
    # Of the photos that are left, the one least like the refused one comes first.
    names = ("sea", "dinner", "sea again", "street")
    ranking = client.app.state.search._finder._ranking
    look = ranking._look[ranking._rows(number[name] for name in names)]
    assert order(wrong=[[number["sea"]]])[0] == number[names[1 + int((look[1:] @ look[0]).argmin())]]
    day = [20210505]
    assert (order(days=day), order(days=day, said=["2021"]), order(days=day, said=["2022"])) == ([number["sea"]], [number["sea"]], [])


def test_a_place_is_named_and_photos_from_elsewhere_are_left_out(client: TestClient) -> None:
    number = _numbers()
    found = _find(client, said=["日本的 red beach"])
    assert found["places"] == [{"name": "日本", "only": True, "photos": 1}]
    assert number["street"] not in {photo for group in found["groups"] for photo in group}
    assert sorted(found["unknown_place"]) == sorted([number["sea again"], number["dinner"]])
    assert _find(client, said=["日本的 red beach"], places={"日本": False})["left"] == 4


def test_a_new_photo_can_be_found_without_a_restart(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(search_find, "_LOOK_AGAIN_S", 0.05)
    assert _find(client, said=["red"])["all"] == 4
    _photo(tmp_path / "photos" / "new.jpg", seed=9)
    _scan(tmp_path / "photos")
    client.app.state.search.look_again()
    client.app.state.picture_maker.look_again()

    client.app.state.search._finder._wake.set()
    client.app.state.search._finder._wake.clear()
    _until(lambda: _find(client, said=["red"])["all"] == 5)


def test_the_memory_is_given_back_when_nobody_searches(client: TestClient, monkeypatch) -> None:
    finder = client.app.state.search._finder
    _find(client, said=["red"])
    monkeypatch.setattr(search_find, "_LOOK_AGAIN_S", 0.01)
    monkeypatch.setattr(search_find, "_KEPT_S", -1.0)
    finder._wake.set()
    _until(lambda: finder._ranking is None and finder._model._sentences is None)
    finder._wake.clear()

    monkeypatch.setattr(search_find, "_KEPT_S", 60.0)
    assert client.post("/api/search/prepare").status_code == 200  # somebody opens the search again
    _until(lambda: finder._ranking is not None and finder._model._sentences is not None)
    assert _find(client, said=["red"])["all"] == 4


def test_who_scrolls_sees_every_photo_once_although_new_ones_are_looked_at_meanwhile(client: TestClient, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(search_find, "_SHOWN", 1)
    first = _find(client, said=["最近"])
    _photo(tmp_path / "photos" / "newest.jpg", seed=9)
    there = tmp_path / "photos" / "newest.jpg"
    there.write_bytes(there.read_bytes().replace(b"2024:05:05", b"2025:05:05"))
    _scan(tmp_path / "photos")
    client.app.state.search.look_again()
    finder = client.app.state.search._finder
    _until(lambda: client.get("/api/search/state").json()["photos"]["parts"] == 5)
    finder._make(is_again=True)

    shown, then = first["groups"], first["next"]
    while then < first["left"]:
        page = _find(client, said=["最近"], start=then)
        shown, then = shown + page["groups"], page["next"]
    assert sorted(photo for group in shown for photo in group) == sorted(set(_numbers().values()) - {_numbers()["newest"]})
    # Asked anew, it is there, and the first. And nobody gets the next photos of another question.
    assert _find(client, said=["最近"])["groups"] == [[_numbers()["newest"]]]
    monkeypatch.setattr(search_find, "_SHOWN", 9)
    dinner = _find(client, said=["dinner"])["groups"]
    _find(client, said=["最近"])
    assert _find(client, said=["dinner"], start=1)["groups"] == dinner[1:]


def test_a_photo_from_taiwan_is_not_offered_beside_a_picked_one_when_japan_was_asked_for(client: TestClient, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(search_find, "_LOOK_AGAIN_S", 0.05)
    for seed, name in ((11, "a"), (12, "b")):  # a minute apart, both in Taiwan
        _photo(tmp_path / "photos" / f"{name}.jpg", seed=seed, place=(25, 121), second=seed)
    _scan(tmp_path / "photos")
    client.app.state.search.look_again()
    _until(lambda: client.get("/api/search/state").json()["photos"]["parts"] == 6)
    client.app.state.search._finder._make(is_again=True)
    number = _numbers()

    def around(said: str) -> list[int]:
        return [photo for group in _find(client, said=[said], right=[[number["a"]]])["around"] for photo in group]

    assert number["b"] in around("red")
    assert number["b"] not in around("日本的 red beach")


def test_when_the_traces_are_gone_they_are_made_again_and_then_found(client: TestClient) -> None:
    for damage in (lambda file: file.unlink(), lambda file: file.write_bytes(b"no file of SQLite" * 500)):
        damage(app_data_root() / "library" / "traces.sqlite")
        client.app.state.search._finder._ranking = None

        def is_found() -> bool:
            answer = client.post("/api/search/find", json={"said": ["red"]})
            assert answer.status_code in (200, 409)
            client.app.state.search._finder._ranking = None
            return answer.status_code == 200 and answer.json()["all"] == 4
        _until(is_found)


def test_half_a_sign_is_no_reason_to_fail(client: TestClient) -> None:
    answer = client.post("/api/search/find", content=b'{"said": ["red \\ud83d"]}', headers={"Content-Type": "application/json"})
    assert (answer.status_code, answer.json()["left"]) == (200, 4)


def test_nobody_can_search_before_the_model_is_here(client: TestClient) -> None:
    (app_data_root() / "search-model" / SENTENCES.name).unlink()
    assert client.post("/api/search/prepare").status_code == 200
    answer = client.post("/api/search/find", json={"said": ["red"]})
    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "search_not_ready")


def test_a_page_of_somebody_else_cannot_search(client: TestClient) -> None:
    assert client.post("/api/search/find", json={}, headers={"Host": "photos.example"}).status_code == 403
    assert client.post("/api/search/find", json={"colour": "plaid"}).status_code == 422
