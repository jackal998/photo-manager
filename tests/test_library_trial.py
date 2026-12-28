"""The search trial: originals stay as they are, a stopped run goes on, the right photo comes first."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import json
import sqlite3
import struct

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from scripts.library_trial import page, simulate, traces
from scripts.library_trial.search import Answer, Clue, Library
from scripts.library_trial.when import When, split_time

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
    found = library.rank(Clue(answers=[Answer(number["a.jpg"], "right"), Answer(number["b.jpg"], "not")]))
    assert {names[photo] for photo in found[:2]} == {"a.jpg", "a2.jpg"}
    assert {names[photo] for photo in found[-2:]} == {"b.jpg", "b2.jpg"}


def test_a_photo_the_user_answered_for_makes_room_for_one_not_seen_yet(tmp_path, photos):
    _photo(photos / "a2.jpg", (201, 31, 31))
    library, names = _read(tmp_path / "store", photos, ColourModel())
    ranked = library.rank(Clue([np.array([1, 0, 0, 0], np.float32)]))
    number = {name: photo for photo, name in names.items()}
    shown = {names[photo] for group in library.moments(ranked, 9, [number["a.jpg"]])[0] for photo in group}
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
            db.execute("INSERT INTO photo VALUES (?, ?, ?, ?, 'all')",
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
    vectors = [kinds[n // 40] + 0.8 * narrow[n // 10] + 0.6 * dice.normal(size=width) for n in range(200)]
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(traces._SCHEMA)
        for photo, vector in enumerate(vectors, 1):
            db.execute("INSERT INTO photo VALUES (?, ?, NULL, ?, 'all')",
                       (photo, f"{photo}.jpg", np.ones(12, np.float32).tobytes()))
            db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)",
                       (photo, traces._packed(vector / np.linalg.norm(vector))))
        return Library(db, width)


def test_saying_which_photo_is_nearest_leads_to_the_wanted_ones_without_one_right_photo_in_sight():
    library, wanted = _library_of_kinds(), set(range(51, 61))
    # 41-50, 61-70 and 71-80 are of the same wide kind as the wanted ones; the others are not.
    shown = [1, 2, 3, 45, 85, 86, 125, 165]
    first = library.rank(Clue(answers=[Answer(45, "nearest", shown)]))[:40]
    assert len(set(first) & set(range(41, 81))) >= 35
    answers = [Answer(45, "nearest", shown), Answer(55, "nearest", [45, 46, 55, 65, 66, 75, 76])]
    assert len(wanted & set(library.rank(Clue(answers=answers))[:10])) >= 9


def test_a_later_answer_does_not_undo_an_earlier_one():
    library = _library_of_kinds()
    wide = Answer(45, "nearest", [1, 45, 85, 125, 165])
    slip = Answer(1, "nearest", [1, 41, 61, 71])
    first = library.rank(Clue(answers=[wide, wide, slip]))[:20]
    assert len(set(first) & set(range(41, 81))) >= 15


def test_judge_counts_what_the_user_said_and_prints_no_clue(tmp_path, photos, capsys):
    store = tmp_path / "store"
    library, _ = _read(store, photos, ColourModel())
    with closing(traces.open_store(store, "colours")) as db:
        client = TestClient(page.build(store, db, library, ColourModel()))
        first = client.post("/api/search", json={"text": "red", "hints": ["2012"]}).json()
        assert (first["groups"], first["undated"]) == ([], 4)
        client.post("/api/search", json={"text": "red", "answers": [{"photo": int(library.ids[0]), "kind": "right"}]})
        client.post("/api/verdict", json={"text": "red", "found": True, "steps": 3})
        client.post("/api/verdict", json={"text": "green", "found": False, "steps": 5})
    with (store / "answers.jsonl").open("a", encoding="utf-8") as notes:
        notes.write('{"text": "of an earlier version", "like": [1], "unlike": []}\n')
    capsys.readouterr()
    page.judge(store, library, ColourModel())
    said = capsys.readouterr().out
    assert "found 1 of 2 clues, steps to narrow it: middle 3" in said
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
        for photo in range(1, 241):
            kind = photo % len(words)
            vector = looks[kind] + 0.7 * dice.normal(size=32)
            db.execute("INSERT INTO photo VALUES (?, ?, NULL, ?, 'all')",
                       (photo, f"P{photo}.jpg", np.ones(12, np.float32).tobytes()))
            db.execute("INSERT INTO trace VALUES (?, 0, 0, ?)", (photo, traces._packed(vector / np.linalg.norm(vector))))
            lines.append(json.dumps({"image/key": f"p{photo}", "zh": {"caption": [f"一个{words[kind]}的"]},
                                     "en": {"caption": [f"kind{kind} " + ("shared" if photo % 9 else "other")]}}))
        library = Library(db, 32)
    captions = tmp_path / "captions.jsonl"
    captions.write_text("\n".join(lines), encoding="utf-8")
    world = simulate.World(library, library.stems(), captions)
    small = [one for one in map(world.wanted, range(30)) if one.photos.sum() <= 10]
    assert all(len({photo % len(words) for photo in library.ids[one.photos]}) == 1 for one in small)
    # A topic that says nothing: only the answers can lead there.
    shares = np.array([simulate.play(library, one, lambda _: np.zeros(32, np.float32), 0.35) for one in small])
    assert shares[:, 0].mean() < 0.3
    assert shares[:, -1].mean() > 0.6
