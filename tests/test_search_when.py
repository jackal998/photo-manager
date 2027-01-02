"""The time in a clue is told apart from its words (``core/app_service/search_when.py``)."""
from __future__ import annotations

from datetime import date

import pytest

from core.app_service.search_when import When, split_time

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
    assert split_time(text, TODAY) == (words, When(is_newest=True))


@pytest.mark.parametrize("text, words, span", [
    ("大概2015年的海邊", "海邊", (20150000, 20159999)),
    ("海邊 2015年左右", "海邊", (20150000, 20159999)),
    ("party around 2015", "party", (20150000, 20159999)),
    ("好像是2013-2014前後 露營", "露營", (20130000, 20149999)),
])
def test_a_time_that_is_said_loosely_is_no_wall(text, words, span):
    assert split_time(text, TODAY) == (words, When(about=[[span]]))


def test_a_month_without_a_year_means_that_month_of_every_year():
    words, when = split_time("12月的東京", TODAY)
    assert words == "東京"
    assert {(20191200, 20191299), (20251200, 20251299)} <= set(when.times[0])
