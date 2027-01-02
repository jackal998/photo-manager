"""A search from what was typed to the photos: a real scan of made-up photos, a tiny model, the app's own addresses."""
from __future__ import annotations

from pathlib import Path
import threading

from fastapi.testclient import TestClient
import pytest

from app.web.main import create_app
from core.app_service import search_find, search_rank
from core.app_service.library_traces import COLOURS
from infrastructure.app_data import app_data_root
from infrastructure.letters import Letters, Written
from infrastructure.library import Library
from infrastructure.model_files import LETTERS_FIND, PICTURES, SENTENCES, WORDS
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
    monkeypatch.setattr("core.app_service.search.LETTERS", [LETTERS_FIND._replace(source="http://127.0.0.1:9/")])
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


def test_a_year_from_the_list_holds_together_with_the_time_that_was_typed(client: TestClient) -> None:
    """Catches: "dinner in 2022" and then 2021 from the list shows the photos of both years, as two typed years do."""
    typed, both = _find(client, said=["2021"])["groups"], _find(client, said=["2021", "2022"])["groups"]
    assert 0 < len(typed) < len(both)
    assert _find(client, year=2021)["groups"] == typed
    assert sorted(_find(client, said=["2021 2022"], year=2021)["groups"]) == sorted(typed)
    assert _find(client, said=["2022"], year=2021)["groups"] == []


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


def _add(client: TestClient, tmp_path: Path, **photos) -> dict[str, int]:
    """More photos in the folder, looked at and ready to be found."""
    for name, known in photos.items():
        _photo(tmp_path / "photos" / f"{name}.jpg", **known)
    _scan(tmp_path / "photos")
    client.app.state.search.look_again()
    client.app.state.picture_maker.look_again()
    _until(lambda: client.get("/api/search/state").json()["photos"]["parts"] == 4 + len(photos))
    client.app.state.search._finder._make(is_again=True)
    return _numbers()


def _shown(found: dict, where: str = "groups") -> set[int]:
    return {photo for group in found[where] for photo in group}


def test_it_is_told_what_became_of_the_photos_without_a_date(client: TestClient, tmp_path: Path) -> None:
    undated = _add(client, tmp_path, scan={"seed": 21, "second": None})["scan"]

    def told(*said: str, **more) -> tuple[int, int, bool]:
        found = _find(client, said=said, **more)
        return found["undated_out"], found["undated_last"], undated in _shown(found)
    assert told("2021") == told("最近的 red", "2021") == (1, 0, False)
    assert told("最近的 red") == (0, 1, True)
    assert told("red") == told("2021", is_loose=True) == (0, 0, True)


def test_a_refused_photo_goes_with_all_that_look_the_same_until_one_is_let_go(client: TestClient, tmp_path: Path) -> None:
    number = _add(client, tmp_path, twin={"seed": 1, "quality": 60})
    assert not {number["dinner"], number["street"]} & _shown(_find(client, wrong=[[number["dinner"], number["street"]]]))
    assert number["twin"] not in _shown(_find(client, wrong=[[number["sea"]]]))
    assert number["twin"] in _shown(_find(client, wrong=[[number["sea"]]], let_go=[number["twin"]]))


def test_photos_from_the_same_time_stand_in_a_row_of_their_own_and_only_there(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    number = _add(client, tmp_path, a={"seed": 11, "second": 1}, b={"seed": 12, "second": 2}, c={"seed": 13, "second": 3})
    monkeypatch.setattr(search_find, "_AROUND", 1)
    found = _find(client, said=["red"], right=[[number["a"]]])
    assert len(_shown(found, "around")) == 1 and [len(apart) for apart in found["minutes"]] == [1]
    assert {number["b"], number["c"]} == {number["b"], number["c"]} & (_shown(found) | _shown(found, "around"))
    assert not _shown(found) & _shown(found, "around")


def test_a_photo_that_is_gone_is_not_found_any_more(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(search_find, "_LOOK_AGAIN_S", 0.05)
    assert _find(client, said=["red"])["all"] == 4
    client.app.state.search._finder._wake.set()
    client.app.state.search._finder._wake.clear()
    (tmp_path / "photos" / "street.jpg").unlink()
    _scan(tmp_path / "photos")
    _until(lambda: _find(client, said=["red"])["all"] == 3)


def test_nothing_goes_on_after_the_app_was_closed(client: TestClient) -> None:
    _find(client, said=["red"])
    client.__exit__(None, None, None)
    _until(lambda: not any(thread.name == "search" and thread.is_alive() for thread in threading.enumerate()))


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


def test_a_word_that_is_written_in_a_photo_finds_it_and_new_texts_are_taken_in(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Catches: letters that were read after the first search are never found."""
    monkeypatch.setattr(search_find, "_LOOK_AGAIN_S", 0.05)
    monkeypatch.setattr(search_find, "_REST", 0)
    monkeypatch.setattr(search_rank, "_WORDS", 1e6)  # a tiny model says anything of a picture; here only the letters count
    number = _numbers()
    sha256 = dict(Library().pictures_wanted())
    _find(client, said=["山田食堂"])

    for name in ("street", "dinner"):
        Letters().keep([Written(sha256[number[name]], 1, "山田食堂")])
        _until(lambda name=name: _find(client, said=["山田食堂"])["groups"][0][0] == number[name])
        Letters().keep([Written(sha256[number[name]], 1, "")])
