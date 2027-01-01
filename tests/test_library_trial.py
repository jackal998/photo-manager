"""The search trial: originals stay as they are, a stopped run goes on, the right photo comes first."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import io
import json
import sqlite3
import struct
import subprocess

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from infrastructure.transcode_service import _resolve_media_tool
from scripts.library_trial import build_meanings, letters, page, selftest, simulate, traces, write
from scripts.library_trial.meanings import Meaning, Meanings
from scripts.library_trial.places import Places
from scripts.library_trial.search import Answer, Clue, Library
from scripts.library_trial.when import When, split_time

RED, GREEN, BLUE = (200, 30, 30), (30, 160, 40), (30, 60, 200)
WIDTH = 4
FFMPEG = _resolve_media_tool("ffmpeg")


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
    found = library.rank(Clue(answers=[Answer(number["a.jpg"], "right"), Answer(number["b.jpg"], "not")]))
    assert {names[photo] for photo in found[:2]} == {"a.jpg", "a2.jpg"}
    assert {names[photo] for photo in found[-2:]} == {"b.jpg", "b2.jpg"}


def test_what_looks_like_a_picked_photo_stays_in_sight_and_what_looks_like_a_refused_one_goes(tmp_path, photos):
    _photo(photos / "a2.jpg", (201, 31, 31))
    library, names = _read(tmp_path / "store", photos, ColourModel())
    ranked = library.rank(Clue([np.array([1, 0, 0, 0], np.float32)]))
    number = {name: photo for photo, name in names.items()}

    def shown(**answered):
        return {names[photo] for group in library.moments(ranked, 9, **answered)[0] for photo in group}
    assert shown(done=[number["a.jpg"]]) == {"a2.jpg", "b.jpg", "c.jpg", "corner.jpg"}
    assert shown(done=[number["a.jpg"]], unwanted=[number["a.jpg"]]) == {"b.jpg", "c.jpg", "corner.jpg"}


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


def test_a_file_that_could_not_be_read_is_tried_again(tmp_path, photos):
    whole = (photos / "a.jpg").read_bytes()
    (photos / "a.jpg").write_bytes(whole[:300])
    store = tmp_path / "store"
    assert len(_read(store, photos, ColourModel())[0].ids) == 3
    (photos / "a.jpg").write_bytes(whole)
    again = ColourModel()
    assert len(_read(store, photos, again)[0].ids) == 4
    assert again.pictures_seen == 1 + len(traces.PARTS)


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg; without it nothing checks which stream of a video is read")
def test_a_motion_photo_with_a_larger_still_beside_the_video_gives_the_video(tmp_path):
    clip = tmp_path / "motion.mp4"
    subprocess.run([
        FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=red:size=320x180:rate=30:duration=1.5",
        "-f", "lavfi", "-i", "color=blue:size=640x360:rate=30:duration=0.03", "-map", "0:v", "-map", "1:v",
        "-disposition:v", "default", "-c:v", "mpeg4", str(clip)], check=True, stdin=subprocess.DEVNULL)
    moments = traces.small_pictures((1, str(clip)))
    assert len(moments) == len(traces._MOMENTS)
    for jpeg in moments:
        with Image.open(io.BytesIO(jpeg)) as image:
            red, _, blue = image.convert("RGB").getpixel((50, 50))
            assert red > 200 and blue < 60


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


def test_a_photo_that_was_taken_out_can_be_found_again_beside_an_unwanted_twin(tmp_path, photos):
    _photo(photos / "a2.jpg", (201, 31, 31))
    store = tmp_path / "store"
    library, names = _read(store, photos, ColourModel())
    number = {name: photo for photo, name in names.items()}
    with closing(traces.open_store(store, "colours")) as db:
        client = TestClient(page.build(store, db, library, ColourModel()))
        clue = {"text": "red", "answers": [{"photo": number["a.jpg"], "kind": "not"}, {"photo": number["b.jpg"], "kind": "right"}]}
        shown = lambda **more: sum(client.post("/api/search", json=clue | more).json()["groups"], [])
        assert number["a2.jpg"] not in shown()
        assert number["a2.jpg"] in shown(out=[number["a2.jpg"]])
        assert client.get("/api/topics").json()[0]["out"] == [number["a2.jpg"]]


def test_an_ended_topic_stays_in_the_list_without_a_picked_photo_and_no_pick_is_lost(tmp_path, photos):
    library, _ = _read(tmp_path / "store", photos, ColourModel())
    one, other = library.ids.tolist()[:2]
    with closing(traces.open_store(tmp_path / "store", "colours")) as db:
        client = TestClient(page.build(tmp_path / "store", db, library, ColourModel()))
        search = lambda text, **more: client.post("/api/search", json={"text": text} | more)
        search("green")  # only typed
        search("blue")
        client.post("/api/verdict", json={"text": "blue", "found": False, "steps": 0})
        search("red", answers=[{"photo": one, "kind": "right"}], hints=["2012"])
        client.post("/api/verdict", json={"text": "red", "found": True, "steps": 1})
        search("red")
        search("red", answers=[{"photo": other, "kind": "not"}])
        listed = [(old["text"], old["found"], [said["photo"] for said in old["answers"]]) for old in client.get("/api/topics").json()]
    assert listed == [("red", True, [one]), ("blue", False, [])]


def _library_of_times(*taken):
    db = sqlite3.connect(":memory:")
    db.executescript(traces._SCHEMA)
    dice = np.random.default_rng(1)
    for number, time in enumerate(taken, 1):
        db.execute("INSERT INTO photo (id, colours, path, taken, state) VALUES (?, ?, ?, ?, 'whole')",
                   (number, np.ones(12, np.float32).tobytes(), f"{number}.jpg", time))
        db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)", (number, dice.normal(size=WIDTH).astype(np.float16).tobytes()))
    return Library(db, WIDTH)


def test_photos_from_the_same_hour_are_offered_in_turn_for_each_picked_one():
    library = _library_of_times(
        "2020-05-01T10:00:00", "2020-05-01T10:01:00", "2020-05-01T10:02:00", "2020-05-01T09:57:00",  # a series around the first
        "2022-08-09T20:00:00", "2022-08-09T20:30:00",  # one photo beside another pick
        "2020-05-01T15:00:00", "2020-05-01", None)  # later that day, a day without a time, nothing at all
    assert library.around([1, 5], [1, 5]) == {2: 1, 6: 30, 3: 2, 4: 3}
    assert list(library.around([1, 5], [1, 5])) == [2, 6, 3, 4]
    assert library.around([8, 9]) == library.around([]) == {}


def test_a_photo_taken_around_a_picked_one_stands_in_its_own_row_and_nowhere_else(tmp_path):
    library = _library_of_times("2020-05-01T10:00:00", "2020-05-01T10:04:00", "2020-05-01T10:05:00", "2021-01-01T10:00:00")
    with closing(traces.open_store(tmp_path, "colours")) as db:
        ask = lambda **clue: TestClient(page.build(tmp_path, db, library, ColourModel())).post("/api/search", json=clue).json()
        wanted, refused = {"photo": 1, "kind": "right"}, {"photo": 3, "kind": "not"}
        found = ask(answers=[wanted])
        assert (found["around"], found["minutes"], found["groups"]) == ([[2], [3]], {"2": 4, "3": 5}, [[4]])
        assert ask(answers=[wanted, refused])["around"] == [[2]]
        assert ask(answers=[wanted], out=[2])["around"] == [[3]]
        assert ask(answers=[refused])["around"] == []


def test_a_self_test_draws_each_photo_once_and_compares_two_pages_without_naming_one(tmp_path, photos, capsys):
    library, names = _read(tmp_path, photos, ColourModel())
    number = {name: photo for photo, name in names.items()}
    with closing(traces.open_store(tmp_path, "colours")) as db:
        into = selftest.draw(tmp_path, db, 2, seed=1)
        assert (len(list(into.glob("*.jpg"))), selftest.clues(into)) == (2, [])  # nobody has filled in a card yet
        drawn = [card["photo"] for folder in (into, selftest.draw(tmp_path, db, 99)) for card in json.loads((folder / "cards.json").read_text())]
        assert sorted(drawn) == sorted(names)
        (into / "cards.json").write_text(json.dumps([
            {"card": 1, "photo": number["a.jpg"], "first": "red", "scraps": ["red"] * 3, "wrong": 0, "years": "", "subject": "red", "exact": "red", "nobody": False},
            {"card": 2, "photo": number["c.jpg"], "first": "blue", "scraps": ["blue"] * 3, "wrong": 0, "years": "", "subject": "", "exact": "", "nobody": True}]))
        assert selftest.clues(into) == [{"card": 1, "said": ["red"] * 4}]

        class OneWord(ColourModel):
            def sentence(self, text):
                return super().sentence(text.split()[0])

        site = TestClient(page.build(into, db, library, OneWord(), selftest.clues(into)))
        right = lambda clue: site.post("/api/search", json=clue).json()
        wrong = lambda clue: right(clue | {"hints": ["blue"]})
        right({"text": "red", "card": 1})
        right({"text": "red", "card": 1, "answers": [{"photo": number["a.jpg"], "kind": "right"}]})
        site.post("/api/verdict", json={"text": "red", "found": True, "steps": 1, "card": 1})
        notes = (into / "answers.jsonl").read_text()
        capsys.readouterr()
        selftest.score(db, into, ["before", "now"], {"before": wrong, "now": right}.get)
        selftest.sheets(db, into, ["before", "now"], {"before": wrong, "now": right}.get)
    said = capsys.readouterr().out
    assert "all words: 100% / 100% / 100% / 100%, 4  |  100% / 100% / 100% / 100%, 1  |  the last page is better for 1, worse for 0" in said
    assert "1 cards, 2 searches; picked the photo itself 1, said found 1" in said
    assert "a.jpg" not in said and "red" not in said
    assert (into / "answers.jsonl").read_text() == notes  # scoring leaves no trace in the notes
    assert len(list(into.glob("sheet-*.jpg"))) == 2


def test_cards_are_written_picture_by_picture_and_a_short_memory_is_enough(tmp_path, photos, capsys):
    library, _ = _read(tmp_path, photos, ColourModel())
    with closing(traces.open_store(tmp_path, "colours")) as db:
        into = selftest.draw(tmp_path, db, 2)
        site = TestClient(selftest.form(into))
        one, other = site.get("/cards").json()
        assert site.get("/picture/1").content == (into / "01.jpg").read_bytes()
        assert site.get("/picture/9").status_code == 404
        site.post("/card/1", json={"first": "red", "scraps": [], "years": "2015年左右", "nobody": False})
        site.post("/card/2", json={"first": "", "scraps": [], "years": "", "nobody": True})
        assert site.post("/card/1", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
        assert selftest.clues(into) == [{"card": 1, "said": ["red", "2015年左右"]}]
        assert [card["photo"] for card in site.get("/cards").json()] == [one["photo"], other["photo"]]
        ask = TestClient(page.build(into, db, library, ColourModel())).post
        selftest.score(db, into, ["now"], lambda _: lambda clue: ask("/api/search", json=clue).json())
    said = capsys.readouterr().out
    assert "all words: 100%" in said and "and one more" not in said


def test_a_model_writes_the_cards_goes_on_after_a_stop_and_no_clue_is_printed(tmp_path, photos, capsys):
    _read(tmp_path, photos, ColourModel())
    card = lambda n, **other: json.dumps({"first": "海邊", "scraps": [f"夕陽{n}", f"石頭{n}", f"帽子{n}", f"風{n}"], "subject": "風景", "exact": "一個人坐在海邊"} | other, ensure_ascii=False)
    asked = []

    def look(picture, attempt, of_text):
        assert not of_text
        asked.append((picture.name, attempt))
        if len(asked) == 2:
            raise KeyboardInterrupt
        # The second picture is answered in Simplified Chinese at first, the third never in a way that can be used.
        return {"01.jpg": card(1), "02.jpg": card(2, first="海边") if not attempt else f"好的：{card(2)}", "03.jpg": "我看不出來"}[picture.name]

    with closing(traces.open_store(tmp_path, "colours")) as db:
        db.execute("UPDATE photo SET taken = '2015-0' || id || '-01T10:00:00'")
        into = selftest.draw(tmp_path, db, 3)
        with pytest.raises(KeyboardInterrupt):
            write.write(db, into, look)
        assert selftest.clues(into) == []
        write.write(db, into, look)
        once = (into / "cards.json").read_bytes()
        write.write(db, into, look)
    assert [name for name, _ in asked] == ["01.jpg", "02.jpg", "02.jpg", "02.jpg", *["03.jpg"] * 5]
    assert not write._understood(card(1, scraps=["顏色", "夕陽", "石頭"]))  # a word of the question given back
    assert (into / "cards.json").read_bytes() == once  # the dice fall the same way for the same draw
    first, second, third = json.loads(once)
    assert (first["first"], second["subject"], third["first"]) == ("海邊", "風景", "")
    assert all(2013 <= int(one["years"][:4]) <= 2017 and one["years"].endswith("年左右") for one in (first, second))
    for one, own, other in ((first, "1", "2"), (second, "2", "1")):
        assert not any("風" in scrap for scrap in one["scraps"])  # it would name the very thing the photo shows
        assert [scrap[-1] for scrap in one["scraps"]] == [other if one["wrong"] == at else own for at in (1, 2, 3)]
    said = capsys.readouterr().out
    assert "cards written 2 of 3" in said and "海" not in said


def test_a_model_that_names_the_thing_itself_is_not_taken_at_its_first_word():
    said = lambda **other: json.dumps({"first": "水鳥", "scraps": ["草地", "夕陽", "石頭", "木橋", "鳥巢"], "subject": "白鳥", "exact": "一隻鳥"} | other, ensure_ascii=False)
    assert write._understood(said()) == {"first": "", "scraps": ["草地", "夕陽", "石頭", "木橋"], "subject": "白鳥", "exact": "一隻鳥"}
    assert write._understood(said(), of_text=True)["first"] == "水鳥"  # a page of text is remembered by its own words
    assert write._understood(said(scraps=["草地", "夕陽", "石頭", "鳥巢"])) is None


def test_only_the_tested_model_is_asked(tmp_path):
    (tmp_path / write.MODEL[0]).write_bytes(b"another model")
    with pytest.raises(write.NotThere):
        write.writer(tmp_path)


def test_the_page_can_look_before_and_after_a_date_and_only_at_written_words(tmp_path):
    library = _library_of_times("2014-05-01T10:00:00", "2015-05-01T10:00:00", "2019-05-01T10:00:00")
    with closing(traces.open_store(tmp_path, "colours")) as db:
        ask = lambda **clue: TestClient(page.build(tmp_path, db, library, ColourModel())).post("/api/search", json=clue).json()
        shown = lambda found: [photo for group in found["groups"] for photo in group]
        exact, loose = ask(text="2015"), ask(text="2015", loose=True)
        assert (shown(exact), exact["timed"]) == ([2], True)
        assert (shown(loose), loose["timed"]) == ([2, 1, 3], True)
        assert not ask()["timed"]
        assert (shown(ask(text="red", written=True)), ask(text="red")["written"]) == ([], 0)


def test_the_first_words_can_be_left_out_and_the_topic_keeps_its_name_and_its_photos(tmp_path, photos):
    store = tmp_path / "store"
    library, names = _read(store, photos, ColourModel())
    number = {name: photo for photo, name in names.items()}
    with closing(traces.open_store(store, "colours")) as db:
        client = TestClient(page.build(store, db, library, ColourModel()))
        clue = {"text": "red", "hints": ["blue"], "without": True, "answers": [{"photo": number["c.jpg"], "kind": "right"}]}
        found = [names[group[0]] for group in client.post("/api/search", json=clue).json()["groups"]]
        assert found[0] == "corner.jpg"  # the other one with blue in it, and not the red one
        topic = client.get("/api/topics").json()[0]
        assert (topic["text"], topic["without"], len(topic["answers"])) == ("red", True, 1)


def test_the_page_says_how_many_are_from_a_place_and_marks_those_nobody_can_tell(tmp_path, world):
    library = _library_of_places(world, [(0, "w", None), (1, "t", None), (0, "", None)])

    class Model:
        def sentence(self, _text):
            return np.eye(4, dtype=np.float32)[0]

    with closing(traces.open_store(tmp_path, "colours")) as db:
        ask = TestClient(page.build(tmp_path, db, library, Model())).post
        bound = ask("/api/search", json={"text": "日本的風景"}).json()
        free = ask("/api/search", json={"text": "日本的風景", "places": {"日本": False}}).json()
    assert (bound["places"], bound["left"], bound["lost"]) == ([{"name": "日本", "strict": True, "inside": 1}], 2, [3])
    assert (free["places"][0]["strict"], free["left"], free["lost"]) == (False, 3, [])


TODAY = date(2026, 3, 4)  # a Wednesday


@pytest.mark.parametrize("text, words, span", [
    ("2012", "", (20120000, 20129999)), ("實驗袍 2012年5月", "實驗袍", (20120500, 20120599)),
    ("2012-05-03", "", (20120503, 20120503)), ("2012年5月3日的婚禮", "婚禮", (20120503, 20120503)),
    ("2015 - 2012", "", (20120000, 20159999)), ("2012到2015年", "", (20120000, 20159999)),
    ("民國 101 年", "", (20120000, 20129999)), ("民國101年", "", (20120000, 20129999)),
    ("去年的聖誕節", "聖誕節", (20250000, 20259999)), ("beach last year", "beach", (20250000, 20259999)),
    ("前年", "", (20240000, 20249999)), ("大前年", "", (20230000, 20239999)), ("三年前的車", "車", (20230000, 20239999)),
    ("上個月", "", (20260200, 20260299)), ("上个月的发票", "发票", (20260200, 20260299)), ("3個月前", "", (20251200, 20251299)),
    ("這個月", "", (20260300, 20260399)), ("昨天的會議", "會議", (20260303, 20260303)), ("2 days ago", "", (20260302, 20260302)),
    ("上週", "", (20260223, 20260301)), ("本週", "", (20260302, 20260308)), ("最近兩年的旅行", "旅行", (20240304, 20260304)),
    ("past 10 days", "", (20260222, 20260304)),
])
def test_the_time_in_a_clue_is_told_apart_from_its_words(text, words, span):
    assert split_time(text, TODAY) == (words, When(times=[[span]]))


@pytest.mark.parametrize("text", ["實驗", "1080p 50mm", "IMG_2012", "2012-99", "型號 2077", "101 年級", "月亮", "年輕人", "三天兩夜"])
def test_words_that_only_look_like_a_time_stay_words(text):
    assert split_time(text, TODAY) == (text, When())


@pytest.mark.parametrize("text, words", [
    ("最近的聚餐", "聚餐"), ("最近幾年的旅行", "旅行"), ("聚餐 最近", "聚餐"), ("recent dinners", "dinners"), ("最新", "")])
def test_recent_asks_for_the_newest_and_not_for_a_picture_of_it(text, words):
    assert split_time(text, TODAY) == (words, When(newest=True))


@pytest.mark.parametrize("text, words, span", [
    ("大概2015年的海邊", "海邊", (20150000, 20159999)),
    ("海邊 2015年左右", "海邊", (20150000, 20159999)),
    ("party around 2015", "party", (20150000, 20159999)),
    ("好像是2013-2014前後 露營", "露營", (20130000, 20149999)),
])
def test_a_time_that_is_said_loosely_is_no_wall(text, words, span):
    assert split_time(text, TODAY) == (words, When(about=[[span]]))


def test_a_loose_year_puts_the_near_years_first_and_loses_no_photo():
    library = _library_of_times("2010-06-01T10:00:00", "2014-12-20T10:00:00", None, "2015-05-01T10:00:00", "2017-06-01T10:00:00")
    assert library.rank(Clue(about=[[(20150000, 20159999)]])) == [4, 2, 5, 3, 1]
    assert library.rank(Clue(times=[[(20150000, 20159999)]])) == [4]


def test_a_month_without_a_year_means_that_month_of_every_year():
    words, when = split_time("12月的東京", TODAY)
    assert words == "東京"
    assert {(20191200, 20191299), (20251200, 20251299)} <= set(when.times[0])


def test_recent_brings_the_last_times_a_thing_happened_and_not_whatever_is_new():
    dice, width = np.random.default_rng(3), 64
    dinner, other = dice.normal(size=width), dice.normal(size=(40, width))
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(traces._SCHEMA)
        for photo in range(1, 401):
            # Every day has 4 photos; each tenth day is a dinner. Day 100 is the newest and no dinner.
            day = (photo - 1) // 4 + 1
            vector = (dinner if day % 10 == 5 else other[day % 40]) + 0.5 * dice.normal(size=width)
            taken = None if day == 15 else f"2020-{1 + day // 28:02}-{1 + day % 28:02}T12:00:00"
            db.execute("INSERT INTO photo (id, path, taken, colours, state) VALUES (?, ?, ?, ?, 'all')",
                       (photo, f"{photo}.jpg", taken, np.ones(12, np.float32).tobytes()))
            db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)", (photo, traces._packed(vector / np.linalg.norm(vector))))
        library = Library(db, width)
    found = library.rank(Clue([(dinner / np.linalg.norm(dinner)).astype(np.float32)], newest=True))
    assert [(photo - 1) // 4 + 1 for photo in found[:8]] == [95] * 4 + [85] * 4
    assert {(photo - 1) // 4 + 1 for photo in found[:12]} <= {95, 85, 75, 65}
    # Without a topic it is simply the newest first.
    assert {(photo - 1) // 4 + 1 for photo in library.rank(Clue(newest=True))[:4]} == {100}


def test_every_photo_can_be_reached_page_by_page_and_none_comes_twice():
    library, ranked, seen, start = _library_of_kinds(), None, [], 0
    ranked = library.rank(Clue())
    while start < len(ranked):
        groups, start = library.moments(ranked, 30, start=start)
        seen += [photo for group in groups for photo in group]
    assert sorted(seen) == sorted(ranked)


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
    found = [names[photo] for photo in library.rank(Clue([red], times=[[(20120000, 20129999)]]))]
    assert found == ["a.jpg", "far.jpg"]
    assert names[library.rank(Clue(names=["old school"]))[0]] == "far.jpg"


def _library_of_kinds():
    """Five kinds of 40 photos, each kind made of four narrower ones of 10. The id says which: 1-10, 11-20, ..."""
    dice, width = np.random.default_rng(1), 64
    kinds, narrow = dice.normal(size=(5, width)), dice.normal(size=(20, width))
    return _library_of([kinds[n // 40] + 0.8 * narrow[n // 10] + 0.6 * dice.normal(size=width) for n in range(200)])


def _library_of(vectors):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(traces._SCHEMA)
        for photo, vector in enumerate(vectors, 1):
            db.execute("INSERT INTO photo (id, path, taken, colours, state) VALUES (?, ?, NULL, ?, 'all')",
                       (photo, f"{photo}.jpg", np.ones(12, np.float32).tobytes()))
            db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)",
                       (photo, traces._packed(vector / np.linalg.norm(vector))))
        return Library(db, len(vectors[0]))


def test_picks_that_only_come_close_lead_to_the_wanted_ones():
    library, wanted = _library_of_kinds(), set(range(51, 61))
    # 41-50, 61-70 and 71-80 are of the same wide kind as the wanted ones; the others are not.
    first = library.rank(Clue(answers=[Answer(photo, "right") for photo in (45, 65, 75)]))[:40]
    assert len(set(first) & set(range(41, 81))) >= 30 and wanted & set(first)
    assert len(wanted & set(library.rank(Clue(answers=[Answer(55, "right"), Answer(45, "not")]))[:10])) >= 9


def test_picks_are_heard_although_all_photos_share_much_more_than_what_tells_them_apart():
    dice, width = np.random.default_rng(2), 64
    # What varies most, such as bright and dark, has nothing to do with the kind.
    loud, kinds = np.linalg.qr(dice.normal(size=(width, 8)))[0].T, np.repeat(np.arange(4), 50)
    vectors = 3 * dice.normal(size=(200, 4)) @ loud[:4] + 2 * loud[4 + kinds] + 0.1 * dice.normal(size=(200, width))
    library = _library_of(vectors)
    found = library.rank(Clue(answers=[Answer(1, "right"), Answer(2, "right"), Answer(3, "right")]))[:50]
    assert sum(photo <= 50 for photo in found) >= 30


def test_a_word_added_after_many_picks_still_changes_what_comes_first():
    library = _library_of_kinds()
    picks = [Answer(photo, "right") for photo in range(41, 81, 2)]
    # A sentence tells photos apart by a few hundredths, as those of the real model do.
    towards = library._mean[50:60].mean(axis=0)
    sentence = 0.08 * towards / np.linalg.norm(towards)
    before, after = (library.rank(Clue(said, answers=picks))[:10] for said in ([], [sentence]))
    assert len(set(before) & set(range(51, 61))) < 7 <= len(set(after) & set(range(51, 61)))


def test_picks_lead_to_their_days_and_a_topic_can_be_opened_again(tmp_path, photos, capsys):
    store, days = tmp_path / "store", {"a.jpg": "2025-05-17T10:00:00", "b.jpg": "2025-05-17T11:00:00", "c.jpg": "2024-01-01T00:00:00"}
    with closing(traces.open_store(store, "colours")) as db:
        traces.add(db, [(path, days.get(path.replace("\\", "/").rsplit("/", 1)[-1])) for path, _ in traces.files_of(photos)])
        traces.read_wholes(db, ColourModel())
        library = Library(db, WIDTH)
        number = {row[1].replace("\\", "/").rsplit("/", 1)[-1]: row[0] for row in db.execute("SELECT id, path FROM photo")}
        client = TestClient(page.build(store, db, library, ColourModel()))
        assert client.get("/api/topics").json() == []
        client.post("/api/search", json={"text": "blue"})
        clue = {"text": "red", "hints": ["2025"], "answers": [{"photo": number["a.jpg"], "kind": "right", "alike": []}]}
        found = client.post("/api/search", json=clue).json()
        assert (found["days"], found["on_days"], found["taken"]) == ([20250517], 2, {str(number["b.jpg"]): 20250517})
        same = client.post("/api/search", json=clue | {"days": found["days"]}).json()
        assert (same["around"], same["groups"]) == ([[number["b.jpg"]]], [])  # an hour later, so in the row of its own
        assert client.get("/api/topics").json() == [clue | {"places": {}, "colour": "", "days": [20250517], "meanings": {},
                                                             "out": [], "without": False, "loose": False, "written": False, "found": None}]
        both = clue["answers"] + [{"photo": number["b.jpg"], "kind": "right"}]
        client.post("/api/search", json=clue | {"answers": both})
    capsys.readouterr()
    page.judge(store, library, ColourModel())
    said = capsys.readouterr().out
    assert "searches 3, words added 1, picked 2 on 1 days with 2 photos, left open" in said
    assert "of 1 later picks 100% were taken on a day of an earlier one; by chance 50.0%" in said
    assert "red" not in said


def test_the_page_shows_the_original_and_says_when_it_is_out_of_reach(tmp_path, photos):
    Image.new("RGB", (3000, 1500), RED).save(photos / "large.jpg")
    store = tmp_path / "store"
    library, names = _read(store, photos, ColourModel())
    large = next(photo for photo, name in names.items() if name == "large.jpg")
    with closing(traces.open_store(store, "colours")) as db:
        client = TestClient(page.build(store, db, library, ColourModel()))
        with Image.open(io.BytesIO(client.get(f"/original/{large}").content)) as shown:
            assert shown.size == (2560, 1280)
        (photos / "large.jpg").unlink()
        assert client.get(f"/original/{large}").status_code == 404
        assert client.get(f"/picture/{large}/0").status_code == 200
        assert client.post(f"/api/reveal/{large}").status_code == 404
        assert client.get("/original/999").status_code == client.post("/api/reveal/999").status_code == 404


def test_judge_counts_what_the_user_said_and_prints_no_clue(tmp_path, photos, capsys):
    store = tmp_path / "store"
    library, _ = _read(store, photos, ColourModel())
    with closing(traces.open_store(store, "colours")) as db:
        client = TestClient(page.build(store, db, library, ColourModel()))
        first = client.post("/api/search", json={"text": "red", "hints": ["2012"]}).json()
        assert (first["groups"], first["undated"]) == ([], 4)
        ids = library.ids.tolist()
        client.post("/api/search", json={"text": "red"})
        picked = [{"photo": ids[0], "kind": "right", "alike": [ids[1]]}, {"photo": ids[2], "kind": "right"}]
        left = client.post("/api/search", json={"text": "red", "answers": picked}).json()["groups"]
        assert left == [[ids[3]]]
        client.post("/api/verdict", json={"text": "red", "found": True, "steps": 3})
        client.post("/api/verdict", json={"text": "green", "found": False, "steps": 5})
    with (store / "answers.jsonl").open("a", encoding="utf-8") as notes:
        notes.write('{"text": "of an earlier version", "like": [1], "unlike": []}\n')
    capsys.readouterr()
    page.judge(store, library, ColourModel())
    said = capsys.readouterr().out
    assert "found 1 of 2 clues, steps to narrow it: middle 3" in said
    assert "round 1: picked 50% of the first 24 photos, 1 clues" in said
    assert "the words and the earlier picks: of 1 photos picked later, 100% come in the first 24" in said
    assert "red" not in said.replace("narrowed", "")


def _raw_photo(path, side=256):
    """A DNG as a camera writes it, without a finished picture inside: grey values behind a colour filter."""
    pixels = np.full((side, side), 9000, "<u2")
    pixels[::2, ::2] = 40000
    pixels = pixels.tobytes()
    matrix = struct.pack("<18i", *(part for row in range(9) for part in (int(row % 4 == 0), 1)))
    tags = [(254, 4, 1, 0), (256, 4, 1, side), (257, 4, 1, side), (258, 3, 1, 16), (259, 3, 1, 1), (262, 3, 1, 32803),
            (271, 2, 5, b"Test\0"), (272, 2, 5, b"Test\0"), (273, 4, 1, None), (274, 3, 1, 1), (277, 3, 1, 1),
            (278, 4, 1, side), (279, 4, 1, len(pixels)), (33421, 3, 2, 2 | 2 << 16), (33422, 1, 4, 0x02010100),
            (50706, 1, 4, 0x00000401), (50708, 2, 5, b"Test\0"), (50717, 4, 1, 65535), (50721, 10, 9, matrix),
            (50778, 3, 1, 21)]
    after = 8 + 2 + 12 * len(tags) + 4
    extra, body = b"", b""
    room = sum(len(value) + len(value) % 2 for *_, value in tags if isinstance(value, bytes))
    for tag, kind, count, value in tags:
        if isinstance(value, bytes):
            extra, value = extra + value + b"\0" * (len(value) % 2), after + len(extra)
        body += struct.pack("<HHII", tag, kind, count, after + room if value is None else value)
    path.write_bytes(b"II*\0" + struct.pack("<IH", 8, len(tags)) + body + bytes(4) + extra + pixels)


def test_a_raw_photo_is_read_and_counted_by_its_kind(tmp_path, photos):
    _raw_photo(photos / "camera.DNG")
    store = tmp_path / "store"
    library, names = _read(store, photos, ColourModel())
    raw = next(photo for photo, name in names.items() if name == "camera.DNG")
    assert library.kind(raw) == "DNG"
    assert library.folded()["DNG"][0] == 1
    with closing(traces.open_store(store, "colours")) as db:
        assert ".dng: all 1, in the list 1" in traces.counts(db, photos)


def test_the_simulated_user_finds_sets_that_people_described_alike(tmp_path):
    dice, lines = np.random.default_rng(2), []
    words = "海滩 汽车 街道 桌子 瀑布 山峰 咖啡 蛋糕 飞机 火车 桥梁 雕像 花朵 森林 湖泊 沙漠 厨房 书架 球场 帆船 教堂 市场 毛衣 时钟".split()
    looks = dice.normal(size=(len(words), 32))
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(traces._SCHEMA)
        for photo in range(1, 721):
            kind = photo % len(words)
            vector = looks[kind] + 0.7 * dice.normal(size=32)
            db.execute("INSERT INTO photo (id, path, taken, colours, state) VALUES (?, ?, NULL, ?, 'all')",
                       (photo, f"P{photo}.jpg", np.ones(12, np.float32).tobytes()))
            db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)", (photo, traces._packed(vector / np.linalg.norm(vector))))
            lines.append(json.dumps({"image/key": f"p{photo}", "zh": {"caption": [f"一个{words[kind]}的"]},
                                     "en": {"caption": [f"kind{kind} " + ("shared" if photo % 9 else "other")]}}))
        library = Library(db, 32)
    captions = tmp_path / "captions.jsonl"
    captions.write_text("\n".join(lines), encoding="utf-8")
    world = simulate.World(library, library.stems(), captions)
    topics = world.topics()
    assert {topic.topic for topic in topics} == set(words)
    assert all(len({photo % len(words) for photo in library.ids[topic.photos]}) == 1 for topic in topics)
    # A topic that says nothing: only the picks can lead there, and only photos that were never shown count.
    shares = np.array([simulate.play(library, world, topic, lambda _: np.zeros(32, np.float32), 0.8, seed)
                       for seed, topic in enumerate(topics)])
    assert shares[:, 0].mean() < 0.3
    assert shares[:, -1].mean() > 0.6


@pytest.fixture(name="world", scope="module")
def _world():
    return Places()


def _anywhere(_place):
    return True


@pytest.mark.parametrize("clue, words, bound", [
    ("和歌山", "", ["和歌山"]), ("住日本", "住", ["日本"]), ("日本的風景", "風景", ["日本"]), ("在花蓮拍的海", "海", ["花蓮"]),
    ("東京 夜景", "夜景", ["東京"]), ("韓國首爾", "", ["韓國", "首爾"]), ("冲绳", "", ["冲绳"]), ("food in Osaka", "food", ["Osaka"]),
    ("日本料理", "日本料理", []), ("大阪燒", "大阪燒", []), ("高山", "高山", []), ("a nice view", "a nice view", []), ("實驗", "實驗", []),
])
def test_a_place_binds_only_when_it_is_large_and_spoken_of_as_a_place(world, clue, words, bound):
    left, found = world.named(clue, _anywhere)
    assert (left, [place.name for place in found if place.strict]) == (words, bound)


def test_the_user_decides_whether_a_place_binds(world):
    assert world.named("日本料理", _anywhere, {"日本": True})[0] == "料理"
    words, found = world.named("日本的風景", _anywhere, {"日本": False})
    assert (words, found[0].strict) == ("日本的風景", False)


def test_a_name_of_a_place_where_no_photo_was_taken_is_an_ordinary_word(world):
    assert world.named("萬博", lambda _: False) == ("萬博", [])


# Wakayama, Osaka, Taipei, Hualien.
SPOTS = {"w": (34.23, 135.17), "o": (34.69, 135.50), "t": (25.04, 121.56), "h": (23.98, 121.61)}


def _library_of_places(world, photos):
    """``photos``: what it shows (0 or 1), where, when."""
    looks = np.eye(4, dtype=np.float32)
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(traces._SCHEMA)
        for photo, (look, where, taken) in enumerate(photos, 1):
            spot = ",".join(map(str, SPOTS[where])) if where else ""
            db.execute("INSERT INTO photo VALUES (?, ?, ?, ?, 'all', ?)",
                       (photo, f"/x/{photo}.jpg", taken, np.ones(12, np.float32).tobytes(), spot))
            db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)", (photo, traces._packed(looks[look])))
        return Library(db, 4, world)


def test_scenery_of_japan_never_shows_a_photo_that_was_taken_in_taiwan(world):
    library = _library_of_places(world, [
        (0, "w", "2020-01-01T10:00:00"), (0, "t", "2020-02-01T10:00:00"), (1, "o", "2020-03-01T10:00:00"),
        (0, "", "2020-04-01T10:00:00"),  # nobody knows where: allowed, but after those that are surely there
        (0, "", "2020-02-01T10:30:00"),  # half an hour after the one in Taipei
        (0, "", None)])
    look = np.eye(4, dtype=np.float32)[0]
    words, places = world.named("日本的風景", lambda place: library.taken_in(place)[0].any())
    ranked = library.rank(Clue([look], [words], places=[(places[0], np.eye(4, dtype=np.float32)[2])]))
    assert ranked[0] == 1
    assert set(ranked) == {1, 3, 4, 6}
    # As a kind of food it may be from anywhere, those from there first.
    _, places = world.named("日本料理", lambda place: library.taken_in(place)[0].any())
    ranked = library.rank(Clue([look], places=[(places[0], look)]))
    assert (ranked[0], set(ranked)) == (1, {1, 2, 3, 4, 5, 6})


def test_two_places_mean_either_unless_one_lies_in_the_other(world):
    library = _library_of_places(world, [(0, where, None) for where in "woth"])
    for clue, right in (("日本 台灣", {1, 2, 3, 4}), ("日本大阪", {2}), ("和歌山 花蓮", {1, 4})):
        _, places = world.named(clue, lambda place: library.taken_in(place)[0].any())
        look = np.eye(4, dtype=np.float32)[0]
        assert set(library.rank(Clue([look], places=[(place, look) for place in places]))) == right


def test_a_region_and_a_town_are_told_from_the_photos_before_and_after(world):
    library = _library_of_places(world, [
        (0, "o", "2020-01-01T08:00:00"), (0, "", "2020-01-01T13:00:00"), (0, "w", "2020-01-01T18:00:00"),
        (0, "", "2020-01-09T13:00:00")])
    japan, wakayama = (world.named(name, _anywhere)[1][0] for name in ("日本", "和歌山"))
    # Between Osaka and Wakayama: surely Japan, and nobody knows which of the two.
    assert library.taken_in(japan)[0].tolist() == [True, True, True, False]
    inside, elsewhere = library.taken_in(wakayama)
    assert (inside.tolist(), elsewhere.tolist()) == ([False, False, True, False], [True, False, False, False])


def test_the_check_of_places_does_not_look_at_the_answer(world):
    # Two trips of a day, eight photos each, and one photo in Taipei in the middle of the second.
    trips = [(0, "w", f"2020-01-01T{hour:02}:00:00") for hour in range(0, 24, 3)]
    trips += [(0, "t" if hour == 12 else "o", f"2020-03-01T{hour:02}:00:00") for hour in range(0, 24, 3)]
    facts = _library_of_places(world, trips).spots()
    assert facts["with a coordinate"] == 16
    assert 0.8 < facts["told country right"] < 1
    # One photo alone tells nothing.
    assert _library_of_places(world, trips[:1]).spots()["told country right"] == 0


def test_coordinates_are_read_from_the_head_and_only_where_the_list_has_one(tmp_path, photos):
    exif = Image.Exif()
    exif.get_ifd(0x8825).update({1: "S", 2: (33.0, 52.0, 10.0), 3: "E", 4: (151.0, 12.0, 30.0)})
    for name in ("south.jpg", "unlisted.jpg"):
        Image.new("RGB", (80, 60), RED).save(photos / name, exif=exif)
    # A raw photo begins as a TIFF, with the same block at its very start.
    (photos / "south.dng").write_bytes(exif.tobytes().removeprefix(b"Exif\0\0"))
    assert traces.spot_of((1, str(photos / "south.jpg"))) == "-33.86944,151.20833"
    assert traces.spot_of((1, str(photos / "a.jpg"))) == ""
    assert traces.spot_of((1, str(photos / "gone.jpg"))) is None
    listed = tmp_path / "list.sqlite"
    with closing(sqlite3.connect(listed)) as db, db:
        db.execute("CREATE TABLE migration_manifest (source_path, gps_present)")
        db.executemany("INSERT INTO migration_manifest VALUES (?, ?)",
                       [(str(photos / "south.jpg"), 1), (str(photos / "south.dng"), 1), (str(photos / "unlisted.jpg"), 0)])
    with closing(traces.open_store(tmp_path / "store", "colours")) as db:
        traces.add(db, traces.files_of(photos))
        traces.read_spots(db, listed)
        spots = {path.replace("\\", "/").rsplit("/", 1)[-1]: spot for path, spot in db.execute("SELECT path, spot FROM photo")}
    assert (spots["south.jpg"], spots["south.dng"], spots["unlisted.jpg"], spots["a.jpg"]) == ("-33.86944,151.20833",) * 2 + ("", "")


def _library_of_letters(world, texts):
    looks = np.eye(4, dtype=np.float32)
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(traces._SCHEMA)
        for photo, text in enumerate(texts, 1):
            db.execute("INSERT INTO photo (id, path, colours, state) VALUES (?, ?, ?, 'all')",
                       (photo, f"/x/{photo}.jpg", np.ones(12, np.float32).tobytes()))
            db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)", (photo, traces._packed(looks[photo % 2])))
            if text is not None:
                db.execute("INSERT INTO written (photo, text) VALUES (?, ?)", (photo, text))
        return Library(db, 4, world)


@pytest.mark.parametrize("words, photo", [
    ("萬博", 2), ("臺灣大學", 3), ("台灣大学", 3), ("coca-cola", 4), ("BMW", 5), ("統一編號 12345678", 6)])
def test_a_word_that_is_written_in_a_photo_brings_it_first(world, words, photo):
    library = _library_of_letters(world, [
        None, "2025 大阪・関西万博", "國立臺灣大學\n化學系", "OSAKACoca Cola", "The BMW shop", "統一編號 12345678", "submwire", "大聲",
        *[""] * 30])
    # The look speaks for the odd photos.
    assert library.rank(Clue([np.eye(4, dtype=np.float32)[1] * 0.02], [words]))[0] == photo
    assert library.showing(words) == {photo}


def test_a_name_on_a_sign_says_more_than_the_same_word_in_a_page_of_text(world):
    library = _library_of_letters(world, ["", "今天一起去吃飯然後去看展覽再搭車回家" * 20 + "萬博", "", "萬博 入口", *["禁止停車"] * 40])
    _, page_of_text, _, sign, *_ = library._lettered("萬博")
    assert sign > 1 and page_of_text < 0.1  # a page of text gains next to nothing
    assert library.rank(Clue(names=["萬博"]))[:2] == [4, 2]
    assert library.showing("萬博") == {2, 4}
    # Who remembers several things may remember a document by a word that stands in it.
    assert library.rank(Clue(names=["吃飯", "展覽"]))[0] == 2
    assert library._lettered("萬博", 0.5)[1] > 1


def test_a_word_that_is_written_nowhere_changes_nothing(world):
    look = np.eye(4, dtype=np.float32)[1]
    library = _library_of_letters(world, ["出口", None, "", "EXIT"])
    assert library.rank(Clue([look], ["瀑布"])) == library.rank(Clue([look]))
    assert _library_of_letters(world, [None, None]).showing("瀑布") == set()


class _Lines:
    """Stands for the model that reads letters."""

    def __init__(self):
        self.asked = 0

    def read(self, _image, _long_side=0):
        self.asked += 1
        return [("出口", 0.9), ("出口", 0.8), ("EXIT", 0.9)]


def test_letters_are_read_once_from_the_small_pictures_with_the_originals_gone(tmp_path, photos):
    store, lines = tmp_path / "store", _Lines()
    _read(store, photos, ColourModel())
    with closing(traces.open_store(store, "colours")) as db:
        found = traces.letters_by_size(db, lines)
        assert found["original at 960"] == found["small picture"] == 8 * found["photos"] > 0
        for photo in photos.iterdir():
            photo.unlink()
        asked = lines.asked
        traces.read_letters(db, lines)
        first = lines.asked
        traces.read_letters(db, lines)
        assert first > asked and lines.asked == first
        assert {text for text, in db.execute("SELECT text FROM written")} == {"出口\nEXIT"}
        assert traces.letters_by_size(db, lines) == {}


@pytest.mark.parametrize("degrees", [0, 20, -35, 90])
def test_the_box_around_a_line_follows_its_angle(degrees):
    turn = np.radians(degrees)
    x, y = np.meshgrid(np.arange(0, 100, 0.5), np.arange(0, 20, 0.5))
    points = np.stack([x.ravel(), y.ravel()], axis=1) @ np.array(
        [[np.cos(turn), np.sin(turn)], [-np.sin(turn), np.cos(turn)]])
    sides = sorted(np.linalg.norm(np.diff(letters._box(np.round(points)), axis=0), axis=1)[:2])
    grown = 1.5 * 100 * 20 / 240 * 2
    assert sides == pytest.approx([20 + grown, 100 + grown], abs=3)


def test_the_signs_of_the_model_are_read_with_their_quotes(tmp_path):
    listed = ["A:", "  character_dict:", "  - 一", "  - ''''", "  - '-'", '  - "\\\\"', "  - '1'", "B: 1", ""]
    (tmp_path / "x.yml").write_text("\n".join(listed), encoding="utf-8")
    assert letters._signs(tmp_path / "x.yml") == ["一", "'", "-", "\\", "1"]


def test_letters_of_the_originals_are_added_once_and_a_lost_drive_loses_nothing(tmp_path, photos, monkeypatch, capsys):
    store, small = tmp_path / "store", _Lines()
    _raw_photo(photos / "camera.DNG")
    _read(store, photos, ColourModel())

    class Large:
        asked = 0

        def read(self, image, _long_side):
            Large.asked += 1
            assert max(image.size) <= 300
            return [("EXIT", 0.9), ("營業時間", 0.9)]

    before = {path.name: path.read_bytes() for path in photos.iterdir()}
    monkeypatch.setattr(traces, "_GONE", 2)
    with closing(traces.open_store(store, "colours")) as db:
        traces.read_letters(db, small)
        away = photos.rename(tmp_path / "away")
        with pytest.raises(traces.DriveGone):
            traces.read_originals(db, Large(), 300)
        assert db.execute("SELECT SUM(original) FROM written").fetchone() == (0,)
        away.rename(photos)
        for _ in range(2):
            traces.read_originals(db, Large(), 300)
        assert Large.asked == len(before)
        said = capsys.readouterr().out
        # Four letters and a line break more on every photo.
        assert f"with letters in the small picture: {len(before)}, the original has more in 100%, 5.0 letters a photo" in said
        assert "opening .dng" in said and "camera" not in said
        assert {row for row in db.execute("SELECT text, original FROM written")} == {("出口\nEXIT\n營業時間", 1)}
    assert {path.name: path.read_bytes() for path in photos.iterdir()} == before


def test_an_original_is_read_upright(tmp_path):
    exif = Image.Exif()
    exif[274] = 6  # held upright, stored lying
    Image.new("RGB", (800, 600), RED).save(tmp_path / "a.jpg", exif=exif)
    assert traces.original_at(str(tmp_path / "a.jpg"), 400).size == (300, 400)
    Image.new("RGB", (800, 600), RED).save(tmp_path / "scan.tif")
    assert traces.original_at(str(tmp_path / "scan.tif"), 400).size == (400, 300)
    (tmp_path / "broken.jpg").write_bytes(b"no picture")
    assert traces.original_at(str(tmp_path / "broken.jpg"), 400) == "damaged"


def test_the_table_of_a_model_is_left_in_the_file_and_the_rest_is_untouched(tmp_path):
    from scripts.library_trial.table import _field, _fields, _number, without_table

    rows = np.arange(400 * 3, dtype=np.float32).reshape(400, 3)
    plain = [b"\x08" + _number(size) for size in (400, 3)]
    table = b"".join([*plain, b"\x10\x01", _field(8, b"rows"), _field(9, rows.tobytes())])
    other = _field(5, b"\x08\x02\x10\x01" + _field(8, b"weights") + _field(9, b"12345678"))
    before, after, end = b"\x08\x08", _field(11, _field(1, b"input_ids")), _field(8, b"version")
    (tmp_path / "model").write_bytes(before + _field(7, other + _field(5, table) + after) + end)

    small, name, read = without_table(tmp_path / "model")

    assert name == "rows" and np.array_equal(read, rows)
    assert [number for number, *_ in _fields(small, 0, len(small))] == [1, 7, 8]
    graph = next(small[start:stop] for number, _, start, stop in _fields(small, 0, len(small)) if number == 7)
    assert graph.startswith(other + after) and small.startswith(before) and small.endswith(end)
    added = graph[len(other + after):]
    assert [number for number, *_ in _fields(added, 0, len(added))] == [11] and b"rows" in added


def test_a_video_fits_by_its_best_moment_and_a_photo_by_itself():
    library = _library_of(np.eye(4)[[0, 1, 2]])
    library._moments = np.array([[0, 0, 1, 0], [0, 0, 0, 1]], np.float32)
    library._moments_of = np.array([2, 2])
    assert library._fit(np.eye(4, dtype=np.float32)[3], 0).tolist() == [0, 0, 1]
    assert library._fit(np.eye(4, dtype=np.float32)[0], 0).tolist() == [1, 0, 0]


def _entry(word, *senses, pos="noun", **more):
    return json.dumps({"word": word, "pos": pos, "senses": [
        {"glosses": [gloss], "tags": tags, "synonyms": [{"word": name} for name in names]} for gloss, tags, names in senses]} | more)


def test_the_list_of_meanings_keeps_what_people_say_today_and_finds_it_by_every_name():
    found = build_meanings.collect([
        _entry("小黃", ("yellow dog (Classifier: 隻)", ["slang"], []), ("excavator (vehicle)", ["Mainland-China"], []),
               ("taxi (vehicle; for hire)", ["Taiwan"], ["計程車", "黃包"]), ("a kind of oriole", ["obsolete"], []),
               forms=[{"form": "小黄", "tags": ["Simplified-Chinese"]}]),
        _entry("計程車", ("taxi (vehicle; for hire)", [], [])),
        _entry("的士", ("synonym of 計程車 (“taxi”)", ["Hong-Kong"], [])),
        _entry("計程", ("a surname", [], []), pos="name"), _entry("而且", ("moreover", [], []), pos="conj"),
        _entry("计程车", ("", ["no-gloss"], []), pos="soft-redirect", redirects=["計程車"])])
    assert found["小黃"].split("\t") == ["taxi|計程車|tw", "yellow dog||", "excavator||cn"]
    assert (found["小黄"], found["计程车"]) == ("=小黃", "=計程車")
    assert (found["的士"], found["黃包"]) == ("taxi|計程車|", "taxi|小黃|tw")
    assert not {"計程", "而且"} & found.keys()


@pytest.fixture(name="meanings", scope="module")
def _meanings():
    return Meanings()


def test_jargon_is_known_in_both_ways_of_writing_and_an_unknown_word_has_no_meaning(meanings):
    assert Meaning("excavator", "挖土機", "tw") in meanings.of("怪手")
    assert [one.english for one in meanings.of("重机")] == [one.english for one in meanings.of("重機")] != []
    assert meanings.of("黃小怪手機") == []


@pytest.mark.parametrize("text, words", [
    ("住日本", ["日本"]), ("白天的城市風景", ["白天", "城市", "風景"]), ("紅色的怪手", ["紅色", "怪手"]), ("honda", []), ("", [])])
def test_the_words_of_a_clue_are_told_apart(meanings, text, words):
    assert list(meanings.within(text)) == words


def test_what_a_word_can_mean_helps_but_the_typed_word_leads_until_the_user_chooses(tmp_path, photos):
    class Model(ColourModel):
        """Takes the nickname for something red, and knows what a taxi and an excavator are."""

        nickname = (1, 0, 0, 0)

        def sentence(self, text):
            known = {"小黃": self.nickname, "taxi": (0, 1, 0, 0), "excavator": (0, 0, 1, 0), "yellow dog": (0, 0, 0, 0)}
            return np.array(known[text], np.float32)

    library, names = _read(tmp_path / "store", photos, ColourModel())
    with closing(traces.open_store(tmp_path / "store", "colours")) as db:
        model = Model()
        ask = TestClient(page.build(tmp_path / "store", db, library, model)).post
        first = lambda **more: [names[group[0]] for group in ask("/api/search", json={"text": "小黃"} | more).json()["groups"]]
        assert {"english": "taxi", "chinese": "計程車", "where": "tw"} in ask("/api/search", json={"text": "小黃"}).json()["meanings"]["小黃"]
        assert first()[0] == "a.jpg"
        chosen = first(meanings={"小黃": ["taxi"]})
        assert chosen[0] == "b.jpg"
        assert chosen.index("a.jpg") < chosen.index("c.jpg")  # the word itself is still heard
        assert set(first(meanings={"小黃": ["taxi", "excavator"]})[:2]) == {"b.jpg", "c.jpg"}
        assert first(meanings={"小黃": ["not in the list"], "別的": ["taxi"]}) == first()
        model.nickname = (0, 0, 0, 0)  # a word the model has never heard: each of its meanings comes, and none is taken for the right one
        assert set(first()[:2]) == {"b.jpg", "c.jpg"}
