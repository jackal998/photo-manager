"""The search trial: originals stay as they are, a stopped run goes on, the right photo comes first."""
from __future__ import annotations

from contextlib import closing
import sqlite3

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from scripts.library_trial import page, traces
from scripts.library_trial.search import Clue, Library, split_time

RED, GREEN, BLUE = (200, 30, 30), (30, 160, 40), (30, 60, 200)
WIDTH = 4


class ColourModel:
    """Stands for the real model: a vector is the average red, green and blue."""

    def __init__(self) -> None:
        self.pictures_seen = 0

    def pictures(self, images):
        self.pictures_seen += len(images)
        found = np.array([[*np.asarray(image, np.float32).mean(axis=(0, 1)), 20] for image in images])
        return (found / np.linalg.norm(found, axis=1, keepdims=True)).astype(np.float32)

    def sentence(self, text):
        found = np.array({"red": [1, 0, 0, 0], "green": [0, 1, 0, 0], "blue": [0, 0, 1, 0]}[text], np.float32)
        return found


def _photo(path, colour, corner=None):
    image = Image.new("RGB", (400, 300), colour)
    if corner:
        image.paste(corner, (0, 0, 160, 120))
    image.save(path, quality=95)
    return path


@pytest.fixture(name="photos")
def _photos(tmp_path):
    folder = tmp_path / "photos"
    folder.mkdir()
    for name, colour in (("a", RED), ("b", GREEN), ("c", BLUE)):
        _photo(folder / f"{name}.jpg", colour)
    _photo(folder / "corner.jpg", (120, 120, 120), corner=BLUE)
    return folder


def _read(store, photos, model):
    with closing(traces.open_store(store, "colours")) as db:
        traces.add(db, traces.files_of(photos))
        traces.read_wholes(db, model)
        traces.read_parts(db, model)
        names = {row[0]: row[1].replace("\\", "/").rsplit("/", 1)[-1] for row in db.execute("SELECT id, path FROM photo")}
        return Library(db, WIDTH), names


def test_originals_keep_every_byte_and_nothing_is_written_beside_them(tmp_path, photos):
    before = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in photos.iterdir()}
    _read(tmp_path / "store", photos, ColourModel())
    assert {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in photos.iterdir()} == before


def test_the_sentence_puts_the_right_photo_first_and_parts_help_the_small_thing(tmp_path, photos):
    library, names = _read(tmp_path / "store", photos, ColourModel())
    red = library.rank(Clue([np.array([1, 0, 0, 0], np.float32)]))
    assert names[red[0]] == "a.jpg"
    blue = np.array([0, 0, 1, 0], np.float32)
    assert [names[photo] for photo in library.rank(Clue([blue]), 1.0)[:2]] == ["c.jpg", "corner.jpg"]


def test_a_wanted_photo_brings_its_like_and_a_refused_one_pushes_its_like_away(tmp_path, photos):
    _photo(photos / "a2.jpg", (190, 40, 50))
    _photo(photos / "b2.jpg", (40, 160, 50))
    library, names = _read(tmp_path / "store", photos, ColourModel())
    number = {name: photo for photo, name in names.items()}
    found = library.rank(Clue(like=[number["a.jpg"]], unlike=[number["b.jpg"]]))
    assert {names[photo] for photo in found[:2]} == {"a.jpg", "a2.jpg"}
    assert {names[photo] for photo in found[-2:]} == {"b.jpg", "b2.jpg"}


def test_a_photo_the_user_answered_for_makes_room_for_one_not_seen_yet(tmp_path, photos):
    _photo(photos / "a2.jpg", (201, 31, 31))
    library, names = _read(tmp_path / "store", photos, ColourModel())
    ranked = library.rank(Clue([np.array([1, 0, 0, 0], np.float32)]))
    number = {name: photo for photo, name in names.items()}
    shown = {names[photo] for group in library.moments(ranked, 9, [number["a.jpg"]]) for photo in group}
    assert shown == {"b.jpg", "c.jpg", "corner.jpg"}


def test_a_stopped_run_goes_on_and_reads_no_photo_twice(tmp_path, photos):
    class Stopped(ColourModel):
        def pictures(self, images):
            if self.pictures_seen:
                raise KeyboardInterrupt
            return super().pictures(images)

    store = tmp_path / "store"
    with closing(traces.open_store(store, "colours")) as db:
        traces.add(db, traces.files_of(photos))
        stopped = Stopped()
        traces.read_wholes(db, stopped)
        with pytest.raises(KeyboardInterrupt):
            traces.read_parts(db, stopped)
    again = ColourModel()
    library, _ = _read(store, photos, again)
    assert again.pictures_seen == 4 * len(traces.PARTS)
    assert library.traces == 4 * (1 + len(traces.PARTS))


def test_a_drive_that_is_gone_stops_the_run_and_loses_no_photo(tmp_path):
    with closing(traces.open_store(tmp_path / "store", "colours")) as db:
        traces.add(db, [(str(tmp_path / "gone" / f"{n}.jpg"), None) for n in range(40)])
        with pytest.raises(traces.DriveGone):
            traces.read_wholes(db, ColourModel())
        assert db.execute("SELECT COUNT(*) FROM photo WHERE state = 'new'").fetchone()[0] == 40


def test_a_damaged_photo_does_not_stop_the_others(tmp_path, photos):
    (photos / "broken.jpg").write_bytes((photos / "a.jpg").read_bytes()[:300])
    library, names = _read(tmp_path / "store", photos, ColourModel())
    assert "broken.jpg" not in {names[photo] for photo in library.ids.tolist()}
    assert len(library.ids) == 4


def test_a_list_gives_each_content_once_and_no_deleted_file(tmp_path):
    path = tmp_path / "list.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE migration_manifest (source_path, source_hash, shot_date, outcome)")
        db.executemany("INSERT INTO migration_manifest VALUES (?, ?, ?, ?)", [
            ("one.jpg", "x", "2020", ""), ("copy.jpg", "x", "2020", ""), ("two.jpg", "y", None, ""),
            ("cleared.jpg", "z", None, "deleted")])
    assert sorted(date or "" for _, date in traces.files_of(path)) == ["", "2020"]


@pytest.mark.parametrize("colour, name", [
    (RED, "red"), (GREEN, "green"), (BLUE, "blue"), ((110, 70, 35), "brown"), ((250, 250, 250), "white"),
    ((10, 10, 10), "black"), ((240, 210, 40), "yellow"), ((245, 170, 190), "pink"),
])
def test_colours_get_the_name_a_person_would_give(colour, name):
    shares = traces.colour_shares(Image.new("RGB", (80, 80), colour))
    assert traces.COLOURS[int(shares.argmax())] == name


def test_the_page_groups_photos_of_one_moment_and_refuses_other_hosts(tmp_path, photos):
    _photo(photos / "a2.jpg", (201, 31, 31))
    store = tmp_path / "store"
    library, names = _read(store, photos, ColourModel())
    with closing(traces.open_store(store, "colours")) as db:
        client = TestClient(page.build(store, db, library, ColourModel()))
        answer = client.post("/api/search", json={"text": "red"}).json()
        assert {names[photo] for photo in answer["groups"][0]} == {"a.jpg", "a2.jpg"}
        assert client.get(f"/picture/{answer['groups'][0][0]}/0").content[:2] == b"\xff\xd8"
        assert client.get("/", headers={"Host": "elsewhere.example"}).status_code == 400
        assert client.post("/api/search", json={}, headers={"Origin": "http://elsewhere.example"}).status_code == 403


@pytest.mark.parametrize("text, words, times", [
    ("實驗", "實驗", []), ("2012", "", [(20120000, 20129999)]), ("實驗袍 2012年5月", "實驗袍", [(20120500, 20120599)]),
    ("2012-05-03", "", [(20120503, 20120503)]), ("2015 - 2012", "", [(20120000, 20159999)]),
    ("民國 101 年", "", [(20120000, 20129999)]), ("民國101年", "", [(20120000, 20129999)]), ("2012-99", "2012-99", []),
    ("1080p 50mm", "1080p 50mm", []),
])
def test_dates_in_a_clue_are_told_apart_from_its_words(text, words, times):
    assert split_time(text) == (words, times)


def test_a_year_and_a_folder_name_narrow_a_topic(tmp_path, photos):
    school = photos / "Old School"
    school.mkdir()
    _photo(school / "far.jpg", (60, 90, 120))
    with closing(traces.open_store(tmp_path / "store", "colours")) as db:
        dates = {"a.jpg": "2012-05-03T10:00:00", "b.jpg": "2013-01-01T00:00:00", "far.jpg": "2012-12-31T23:59:59"}
        traces.add(db, [(path, dates.get(path.replace("\\", "/").rsplit("/", 1)[-1])) for path, _ in traces.files_of(photos)])
        traces.read_wholes(db, ColourModel())
        library = Library(db, WIDTH)
        names = {row[0]: row[1].replace("\\", "/").rsplit("/", 1)[-1] for row in db.execute("SELECT id, path FROM photo")}
    red = np.array([1, 0, 0, 0], np.float32)
    found = [names[photo] for photo in library.rank(Clue([red], times=[(20120000, 20129999)]))]
    assert found == ["a.jpg", "far.jpg"]
    assert names[library.rank(Clue(names=["old school"]))[0]] == "far.jpg"


def test_a_mixed_result_is_offered_as_kinds_and_a_picked_kind_comes_first(tmp_path, photos):
    for name, colour in (("r", RED), ("g", GREEN), ("b", BLUE)):
        for n in range(8):
            _photo(photos / f"{name}{n}.jpg", tuple(min(255, part + 3 * n) for part in colour))
    library, names = _read(tmp_path / "store", photos, ColourModel())
    kinds = library.directions(library.rank(Clue()))
    green = next(kind for kind in kinds if names[kind[0]].startswith("g"))
    first = [names[photo] for photo in library.rank(Clue(directions=[green]))[:8]]
    assert sum(name.startswith(("g", "b.")) for name in first) == 8


def test_judge_counts_what_the_user_said_and_prints_no_clue(tmp_path, photos, capsys):
    store = tmp_path / "store"
    library, _ = _read(store, photos, ColourModel())
    with closing(traces.open_store(store, "colours")) as db:
        client = TestClient(page.build(store, db, library, ColourModel()))
        first = client.post("/api/search", json={"text": "red", "hints": ["2012"]}).json()
        assert (first["groups"], first["undated"]) == ([], 4)
        client.post("/api/search", json={"text": "red", "like": [int(library.ids[0])]})
        client.post("/api/verdict", json={"text": "red", "found": True, "steps": 3})
        client.post("/api/verdict", json={"text": "green", "found": False, "steps": 5})
    capsys.readouterr()
    page.judge(store, library, ColourModel())
    said = capsys.readouterr().out
    assert "found 1 of 2 clues, steps to narrow it: middle 3" in said
    assert "red" not in said.replace("narrowed", "")
