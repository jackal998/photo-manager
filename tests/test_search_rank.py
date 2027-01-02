"""The order in which photos fit a clue (``core/app_service/search_rank.py``) and the names of places (``infrastructure/places.py``)."""
from __future__ import annotations

import numpy as np
import pytest

from core.app_service.search_rank import Clue, Ranking
from infrastructure.library import PhotoFacts
from infrastructure.places import Places
from infrastructure.search_model import WIDTH
from infrastructure.traces import PARTS, WHOLE, Trace

# Wakayama, Osaka, Taipei, Hualien.
SPOTS = {"w": (34.23, 135.17), "o": (34.69, 135.50), "t": (25.04, 121.56), "h": (23.98, 121.61)}


@pytest.fixture(name="world", scope="module")
def _world() -> Places:
    return Places()


def _look(number: int) -> np.ndarray:
    return np.eye(WIDTH, dtype=np.float32)[number]


def _ranking(world: Places, photos) -> Ranking:
    """``photos``: for each its vector or vectors, and what else the library knows. They are numbered from 1 on."""
    facts, traces = [], []
    for number, (vectors, known) in enumerate(photos, 1):
        vectors = np.atleast_2d(vectors)
        lat, lon = SPOTS[known["spot"]] if known.get("spot") else (None, None)
        facts.append(PhotoFacts(number, str(number), known.get("taken"), lat, lon, known.get("is_video", False),
                                known.get("paths", [f"/x/{number}.jpg"])))
        traces.append(Trace(str(number), PARTS if len(vectors) > 1 else WHOLE, known.get("colours", np.full(12, 1 / 12)), vectors))
    return Ranking(facts, traces, world)


def _unit(vectors: np.ndarray) -> np.ndarray:
    return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype(np.float32)


@pytest.fixture(name="kinds", scope="module")
def _kinds(world: Places) -> Ranking:
    """Five kinds of 600 photos, each kind made of four narrower ones of 150. The number says which: 1-150, 151-300, ...

    There are more photos than numbers in a vector, as in a library that somebody searches."""
    dice = np.random.default_rng(1)
    wide, narrow = dice.normal(size=(5, WIDTH)), dice.normal(size=(20, WIDTH))
    vectors = np.array([wide[n // 600] + 0.8 * narrow[n // 150] + 0.6 * dice.normal(size=WIDTH) for n in range(3000)])
    return _ranking(world, [(vector, {}) for vector in _unit(vectors)])


class _Counted(np.ndarray):
    """Counts how often somebody asks how many vectors these are."""

    asked = 0

    def __len__(self) -> int:
        _Counted.asked += 1
        return self.shape[0]


@pytest.mark.parametrize("parts", [0, 5])
def test_the_work_for_each_photo_does_not_grow_with_the_library(world: Places, parts: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Catches: while the photos are looked at for the first time, the first answer took 17 seconds."""
    monkeypatch.setattr(_Counted, "asked", 0)
    vectors = np.repeat(_look(0)[None], 1 + parts, axis=0).view(_Counted)
    facts = [PhotoFacts(number, str(number), None, None, None, False, [f"/x/{number}.jpg"]) for number in range(700)]
    Ranking(facts, [Trace(str(number), PARTS if parts else WHOLE, np.ones(12), vectors) for number in range(700)], world)
    assert _Counted.asked < 10 * 700


# --- Words ------------------------------------------------------------------------------------


def test_the_sentence_puts_the_right_photo_first_and_a_part_helps_what_is_small(world: Places) -> None:
    small = np.stack([_look(0), *[_look(0)] * 4, _look(1)])
    found = _ranking(world, [(_look(0), {}), (small, {}), (_look(1), {}), (_look(2), {})]).rank(Clue(0.1 * _look(1), ["a"]))
    assert found[:2] == [3, 2]


def test_a_video_fits_by_its_best_moment(world: Places) -> None:
    video = np.stack([_look(0), _look(2), _look(3)])
    ranking = _ranking(world, [(_look(0) + _look(1), {}), (video, {"is_video": True}), (_look(1), {})])
    assert ranking.rank(Clue(0.1 * _look(3), ["a"]))[0] == 2
    assert ranking.rank(Clue(0.1 * _look(0), ["a"]))[0] == 2  # wholly in one moment of it, and by half in the photo


def test_the_name_of_a_folder_or_of_any_copy_is_heard_but_not_what_all_have(world: Places) -> None:
    ranking = _ranking(world, [
        (_look(0), {"paths": ["D:/Photos/a.jpg"]}), (_look(1), {"paths": ["D:/Photos/b.jpg", "D:/Photos/Old School/b2.jpg"]}),
        (_look(2), {"paths": ["D:/Photos/c.jpg"], "taken": "2020-01-01T10:00:00"})])
    assert ranking.rank(Clue(names=["old school"]))[0] == 2
    assert ranking.rank(Clue(names=["photos"])) == [3, 1, 2]  # only the newer one comes first


def test_a_colour_brings_the_pictures_that_have_most_of_it(world: Places) -> None:
    shares = [np.eye(12)[0] * 0.9 + np.eye(12)[5] * 0.1, np.eye(12)[5], np.eye(12)[0] * 0.3 + np.eye(12)[5] * 0.7]
    ranking = _ranking(world, [(_look(at), {"colours": share}) for at, share in enumerate(shares)])
    assert ranking.rank(Clue(colour="red")) == [1, 3, 2]
    assert ranking.rank(Clue(colour="blue")) == [2, 3, 1]


def test_only_videos_or_only_photos(world: Places) -> None:
    ranking = _ranking(world, [(_look(0), {}), (_look(0), {"is_video": True}), (_look(1), {"is_video": True})])
    assert ranking.rank(Clue(0.1 * _look(0), ["a"], kind="video")) == [2, 3]
    assert ranking.rank(Clue(0.1 * _look(0), ["a"], kind="photo")) == [1]
    assert ranking.rank(Clue(kind="video")) == [2, 3]


def test_what_fits_equally_well_comes_with_the_newest_first_whatever_was_looked_at_first(world: Places) -> None:
    ranking = _of_times(world, "2020-05-01T10:00:00", "2020-05-01T18:00:00", None, "2020-05-01T12:00:00", "2020-04-30T20:00:00")
    assert ranking.rank(Clue()) == [2, 4, 1, 5, 3]
    assert ranking.rank(Clue(times=[[(20200000, 20209999)]])) == [2, 4, 1, 5]


def test_two_photos_with_one_content_are_both_found(world: Places) -> None:
    facts = [PhotoFacts(number, "same", None, None, None, False, ["/x"]) for number in (1, 2)]
    assert Ranking(facts, [Trace("same", WHOLE, np.ones(12), _look(0)[None])], world).rank(Clue()) == [1, 2]


# --- Picked photos ----------------------------------------------------------------------------


def test_picks_that_only_come_close_lead_to_the_wanted_ones(kinds: Ranking) -> None:
    wanted = set(range(751, 901))
    # The picks are of the same wide kind as the wanted ones, and each of another narrow one. By chance it would be 120.
    first = kinds.rank(Clue(right=[650, 950, 1100]))[:600]
    assert len(set(first) & set(range(601, 1201))) >= 360 and wanted & set(first)
    assert len(wanted & set(kinds.rank(Clue(right=[800], wrong=[650]))[:150])) >= 130


def test_picks_are_heard_although_all_photos_share_much_more_than_what_tells_them_apart(world: Places) -> None:
    dice, width = np.random.default_rng(2), WIDTH
    # What varies most, such as bright and dark, has nothing to do with the kind.
    loud, kinds = np.linalg.qr(dice.normal(size=(width, 8)))[0].T, np.repeat(np.arange(4), 50)
    vectors = 3 * dice.normal(size=(200, 4)) @ loud[:4] + 2 * loud[4 + kinds] + 0.1 * dice.normal(size=(200, width))
    found = _ranking(world, [(vector, {}) for vector in _unit(vectors)]).rank(Clue(right=[1, 2, 3]))[:50]
    assert sum(photo <= 50 for photo in found) >= 30


def test_a_word_added_after_many_picks_still_changes_what_comes_first(kinds: Ranking) -> None:
    picks, wanted = list(range(601, 1201, 30)), set(range(751, 901))
    # A sentence tells photos apart by a few hundredths, as those of the real model do.
    sentence = 0.08 * _unit(kinds._mean[750:900].mean(axis=0, keepdims=True))[0]
    before, after = (kinds.rank(Clue(said, right=picks))[:100] for said in (None, sentence))
    assert len(set(before) & wanted) < 25 and len(set(after) & wanted) > 50  # a quarter of the wide kind are wanted ones


def test_a_refused_photo_sends_its_kind_to_the_back(kinds: Ranking) -> None:
    unwanted = set(range(601, 751))
    without, with_it = (len(unwanted & set(kinds.rank(Clue(right=[610, 800], wrong=wrong))[:300])) for wrong in ([], [650, 700]))
    assert without > 100 and with_it < without / 2


def test_picks_are_also_compared_by_what_is_in_their_parts(world: Places) -> None:
    dice = np.random.default_rng(3)
    whole, parts = dice.normal(size=(60, WIDTH)), np.repeat(dice.normal(size=(2, WIDTH)), 30, axis=0)
    photos = [(np.stack([_unit(one[None])[0], *_unit(part + 0.3 * dice.normal(size=(5, WIDTH)))]), {}) for one, part in zip(whole, parts)]
    found = _ranking(world, photos).rank(Clue(right=[31, 32, 33]))[:30]
    assert sum(photo > 30 for photo in found) >= 24


def test_several_words_count_more_than_one_against_the_same_picks(kinds: Ranking) -> None:
    sentence, wanted = 0.03 * _unit(kinds._mean[:150].mean(axis=0, keepdims=True))[0], set(range(1, 151))
    one, several = (len(wanted & set(kinds.rank(Clue(sentence, names, right=list(range(601, 1201, 30))))[:150])) for names in (["a"], ["a", "b"]))
    assert several > one + 30


# --- Times ------------------------------------------------------------------------------------


def _of_times(world: Places, *taken: str | None) -> Ranking:
    dice = np.random.default_rng(1)
    return _ranking(world, [(vector, {"taken": time}) for vector, time in zip(_unit(dice.normal(size=(len(taken), WIDTH))), taken)])


def test_a_loose_year_puts_the_near_years_first_and_loses_no_photo(world: Places) -> None:
    ranking = _of_times(world, "2010-06-01T10:00:00", "2014-12-20T10:00:00", None, "2015-05-01T10:00:00", "2017-06-01T10:00:00")
    assert ranking.rank(Clue(about=[[(20150000, 20159999)]])) == [4, 2, 5, 3, 1]
    assert ranking.rank(Clue(times=[[(20150000, 20159999)]])) == [4]


def test_what_fits_very_well_is_not_lost_because_the_year_was_remembered_wrongly(world: Places) -> None:
    ranking = _ranking(world, [(_look(0), {"taken": "1990-05-05T10:00:00"}),
                               *[(_look(number), {"taken": f"{2000 + number}-05-05T10:00:00"}) for number in range(1, 20)]])
    about = [[(20150000, 20159999)]]
    assert ranking.rank(Clue(0.1 * _look(0), ["a"], about=about))[0] == 1


def test_recent_brings_the_last_times_a_thing_happened_and_not_whatever_is_new(world: Places) -> None:
    dice, width = np.random.default_rng(3), WIDTH
    dinner, other, photos = dice.normal(size=width), dice.normal(size=(40, width)), []
    for photo in range(400):
        # Every day has 4 photos; each tenth day is a dinner. Day 100 is the newest and no dinner.
        day = photo // 4 + 1
        vector = (dinner if day % 10 == 5 else other[day % 40]) + 0.5 * dice.normal(size=width)
        photos.append((_unit(vector[None])[0], {"taken": None if day == 15 else f"2020-{1 + day // 28:02}-{1 + day % 28:02}T12:00:00"}))
    ranking, day_of = _ranking(world, photos), lambda photo: (photo - 1) // 4 + 1
    found = ranking.rank(Clue(_unit(dinner[None])[0], ["dinner"], is_newest=True))
    assert [day_of(photo) for photo in found[:8]] == [95] * 4 + [85] * 4
    assert {day_of(photo) for photo in found[:12]} <= {95, 85, 75, 65}
    # Without a topic it is simply the newest first.
    assert {day_of(photo) for photo in ranking.rank(Clue(is_newest=True))[:4]} == {100}


def test_photos_from_the_same_hour_are_offered_in_turn_for_each_picked_one(world: Places) -> None:
    ranking = _of_times(
        world,
        "2020-05-01T10:00:00", "2020-05-01T10:01:00", "2020-05-01T10:02:00", "2020-05-01T09:57:00",  # a series around the first
        "2022-08-09T20:00:00", "2022-08-09T20:30:00",  # one photo beside another pick
        "2020-05-01T15:00:00", "2020-05-01T00:00:00", None)  # later that day, a day without a time, nothing at all
    everything = range(1, 10)
    assert ranking.around([1, 5], everything, [1, 5]) == {2: 1, 6: 30, 3: 2, 4: 3}
    assert ranking.around([1, 5], {1, 3, 6}, [1, 5]) == {6: 30, 3: 2}  # the rest is of another place, or another time
    assert list(ranking.around([1, 5], everything, [1, 5])) == [2, 6, 3, 4]
    assert ranking.around([8, 9], everything) == ranking.around([], everything) == {}


# --- Places -----------------------------------------------------------------------------------


def _anywhere(_place) -> bool:
    return True


@pytest.mark.parametrize("clue, words, bound", [
    ("和歌山", "", ["和歌山"]), ("住日本", "住", ["日本"]), ("日本的風景", "風景", ["日本"]), ("在花蓮拍的海", "海", ["花蓮"]),
    ("東京 夜景", "夜景", ["東京"]), ("韓國首爾", "", ["韓國", "首爾"]), ("冲绳", "", ["冲绳"]), ("food in Osaka", "food", ["Osaka"]),
    ("日本旅行", "旅行", ["日本"]), ("日本海邊", "海邊", ["日本"]), ("日本神社", "日本神社", []), ("日本遊戲", "日本遊戲", []),
    # Places that are joined are meant as places together or not at all. 和 can also begin the next word.
    ("去日本和韓國玩", "玩", ["日本", "韓國"]), ("在日本和韓國吃拉麵", "吃拉麵", ["日本", "韓國"]), ("日本到韓國", "", ["日本", "韓國"]),
    ("from Tokyo to Kyoto", "", ["Tokyo", "Kyoto"]), ("日本、韓國料理", "日本、韓國料理", []), ("日本和高山", "高山", ["日本", "高山"]),
    ("日本和台灣", "", ["日本", "台灣"]), ("日本與台灣的夜景", "夜景", ["日本", "台灣"]), ("京都或大阪的寺廟", "寺廟", ["京都", "大阪"]),
    ("日本、韓國和台灣", "", ["日本", "韓國", "台灣"]), ("temples in Kyoto and Osaka", "temples", ["Kyoto", "Osaka"]),
    ("Japan and Korea", "", ["Japan", "Korea"]), ("日本和歌山", "", ["日本", "和歌山"]), ("日本和服", "日本和服", []), ("日本和牛", "日本和牛", []), ("東京與海", "東京與海", []),
    ("韓國或日本料理", "韓國或日本料理", []), ("日本料理", "日本料理", []), ("大阪燒", "大阪燒", []), ("高山", "高山", []), ("a nice view", "a nice view", []), ("實驗", "實驗", []),
])
def test_a_place_binds_only_when_it_is_large_and_spoken_of_as_a_place(world: Places, clue: str, words: str, bound: list[str]) -> None:
    left, found = world.named(clue, _anywhere)
    assert (left, [place.name for place in found if place.is_strict]) == (words, bound)


def test_korea_is_the_country_and_not_only_a_small_place_of_that_name(world: Places) -> None:
    korea, = world.named("in Korea", _anywhere)[1]
    assert korea.areas > world.named("in South Korea", _anywhere)[1][0].areas


def test_the_user_decides_whether_a_place_binds(world: Places) -> None:
    assert world.named("日本料理", _anywhere, {"日本": True})[0] == "料理"
    words, found = world.named("日本的風景", _anywhere, {"日本": False})
    assert (words, found[0].is_strict) == ("日本的風景", False)


def test_a_name_of_a_place_where_no_photo_was_taken_is_an_ordinary_word(world: Places) -> None:
    for clue in ("萬博", "Turkey dinner", "a China cup", "日本料理"):
        assert world.named(clue, lambda _: False) == (clue, [])


def test_an_unseen_town_beside_a_country_is_a_word_and_the_country_still_binds(world: Places) -> None:
    words, found = world.named("日本和高山", lambda place: place.name == "日本")
    assert (words, [(place.name, place.is_strict) for place in found]) == ("高山", [("日本", True)])


@pytest.mark.parametrize("clue, words", [("日本的風景", "風景"), ("scenery in Japan", "scenery")])
def test_who_was_never_in_a_country_does_not_get_the_photos_of_another(world: Places, clue: str, words: str) -> None:
    ranking = _ranking(world, [(_look(0), {"spot": "t"}), (_look(1), {})])
    left, places = world.named(clue, lambda place: ranking.taken_in(place)[0].any())
    assert (left, ranking.rank(Clue(places=[(places[0], _look(2))]))) == (words, [2])


def test_a_photo_from_just_after_one_in_taiwan_is_not_of_an_unknown_place_because_the_next_is_from_japan(world: Places) -> None:
    ranking = _ranking(world, [(_look(0), {"spot": spot, "taken": f"2020-01-01T{time}:00"}) for spot, time in (
        ("t", "08:00"), ("", "08:05"), ("o", "20:00"), ("", "14:00"))])
    japan = world.named("日本", _anywhere)[1]
    assert ranking.unknown_place(japan) == {4}


def test_a_place_is_found_behind_a_sign_that_becomes_two_when_it_is_made_small(world: Places) -> None:
    assert world.named("Straße in Osaka", _anywhere)[0] == "Strasse"


def test_a_folder_named_after_a_place_counts_unless_the_photo_itself_says_otherwise(world: Places) -> None:
    ranking = _ranking(world, [(_look(0), {"paths": ["/大阪/1.jpg"]}), (_look(0), {"paths": ["/大阪/2.jpg"], "spot": "t"}),
                               (_look(0), {}), (_look(0), {}), (_look(0), {})])
    osaka = world.named("大阪", _anywhere)[1][0]
    inside, elsewhere = ranking.taken_in(osaka)
    assert (inside.tolist()[:2], elsewhere.tolist()[:2]) == ([True, False], [False, True])


def test_scenery_of_japan_never_shows_a_photo_that_was_taken_in_taiwan(world: Places) -> None:
    ranking = _ranking(world, [(_look(look), {"spot": spot, "taken": taken}) for look, spot, taken in (
        (0, "w", "2020-01-01T10:00:00"), (0, "t", "2020-02-01T10:00:00"), (1, "o", "2020-03-01T10:00:00"),
        (0, "", "2020-04-01T10:00:00"),  # nobody knows where: allowed, but after those that are surely there
        (0, "", "2020-02-01T10:30:00"),  # half an hour after the one in Taipei
        (0, "", None))])
    words, places = world.named("日本的風景", lambda place: ranking.taken_in(place)[0].any())
    ranked = ranking.rank(Clue(_look(0), [words], places=[(places[0], _look(2))]))
    assert ranked[0] == 1
    assert set(ranked) == {1, 3, 4, 6}
    assert ranking.unknown_place(places) == {4, 6}
    # As a kind of food it may be from anywhere, those from there first.
    _, places = world.named("日本料理", lambda place: ranking.taken_in(place)[0].any())
    ranked = ranking.rank(Clue(_look(0), ["日本料理"], places=[(places[0], _look(0))]))
    assert (ranked[0], set(ranked)) == (1, {1, 2, 3, 4, 5, 6})


def test_two_places_mean_either_unless_one_lies_in_the_other(world: Places) -> None:
    ranking = _ranking(world, [(_look(0), {"spot": spot}) for spot in "woth"])
    for clue, right in (("日本 台灣", {1, 2, 3, 4}), ("日本大阪", {2}), ("和歌山 花蓮", {1, 4})):
        _, places = world.named(clue, lambda place: ranking.taken_in(place)[0].any())
        assert set(ranking.rank(Clue(_look(0), ["a"], places=[(place, _look(0)) for place in places]))) == right


def test_a_region_and_a_town_are_told_from_the_photos_before_and_after(world: Places) -> None:
    ranking = _ranking(world, [(_look(0), {"spot": spot, "taken": f"2020-01-{day}T{hour}:00:00"}) for spot, day, hour in (
        ("o", "01", "08"), ("", "01", "13"), ("w", "01", "18"), ("", "09", "13"))])
    japan, wakayama = (world.named(name, _anywhere)[1][0] for name in ("日本", "和歌山"))
    # Between Osaka and Wakayama: surely Japan, and nobody knows which of the two.
    assert ranking.taken_in(japan)[0].tolist() == [True, True, True, False]
    inside, elsewhere = ranking.taken_in(wakayama)
    assert (inside.tolist(), elsewhere.tolist()) == ([False, False, True, False], [True, False, False, False])


# --- What is shown ----------------------------------------------------------------------------


def test_every_photo_can_be_reached_page_by_page_and_none_comes_twice(kinds: Ranking) -> None:
    ranked, seen, start = kinds.rank(Clue()), [], 0
    while start < len(ranked):
        groups, start = kinds.moments(ranked, 30, start=start)
        seen += [photo for group in groups for photo in group]
    assert sorted(seen) == sorted(ranked) == list(range(1, 3001))


def test_what_looks_like_a_picked_photo_stays_in_sight_and_what_looks_like_a_refused_one_goes(world: Places) -> None:
    twin = _unit((_look(0) + 0.1 * _look(1))[None])[0]
    ranking = _ranking(world, [(_look(0), {}), (twin, {}), (_look(1), {}), (_look(2), {})])

    def shown(**answered) -> list[list[int]]:
        return ranking.moments([1, 2, 3, 4], 9, **answered)[0]
    assert shown() == [[1, 2], [3], [4]]
    assert shown(done=[1]) == [[2], [3], [4]]
    assert shown(done=[1], unwanted=[1]) == [[3], [4]]
    assert shown(done=[1], unwanted=[1], let_go=[2]) == [[2], [3], [4]]


def test_an_empty_library_has_an_answer(world: Places) -> None:
    ranking = _ranking(world, [])
    place = world.named("日本", _anywhere)[1][0]
    assert ranking.rank(Clue(_look(0), ["a"], right=[7], is_newest=True, places=[(place, _look(0))])) == []
    assert ranking.moments([], 9) == ([], 0)
