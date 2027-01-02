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
    ("past 10 days", "", (20260222, 20260304)), ("十二年前", "", (20140000, 20149999)), ("二十年前的老家", "老家", (20060000, 20069999)),
    ("近三天", "", (20260301, 20260304)), ("台北 上週", "台北", (20260223, 20260301)), ("上上個月", "", (20260100, 20260199)),
    ("這個星期天", "", (20260308, 20260308)), ("上週末的海邊", "海邊", (20260228, 20260301)), ("上週一起爬山", "一起爬山", (20260223, 20260301)),
    ("2015年以前的車", "車", (1, 20159999)), ("2015年之後", "", (20150000, 99999999)), ("party before 2015", "party", (1, 20149999)),
    ("2014年12月至2015年2月", "", (20141200, 20150299)), ("2015年5月到7月", "", (20150500, 20150799)),
    ("2015-5-3~2015-5-10", "", (20150503, 20150510)), ("8月15日 2014", "", (20140815, 20140815)), ("May 2015", "", (20150500, 20150599)),
    ("2015年的12月", "", (20151200, 20151299)),
])
def test_the_time_in_a_clue_is_told_apart_from_its_words(text, words, span):
    assert split_time(text, TODAY) == (words, When(times=[[span]]))


@pytest.mark.parametrize("text", ["實驗", "1080p 50mm", "IMG_2012", "2012-99", "型號 2077", "101 年級", "月亮", "年輕人", "三天兩夜",
                                  "日本周遊", "日本週末", "日本月台", "晚上月亮", "海上月亮", "附近三天兩夜", "數十年前", "1000年前",
                                  "目前年齡", "今天氣很好"])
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


@pytest.mark.parametrize("text, words", [
    ("去年和今年", ""), ("2025 2026", ""), ("2025年或2026年的海", "海"), ("2025 beach 2026", "beach"), ("去年、今年", "")])
def test_of_two_times_that_exclude_each_other_any_will_do(text, words):
    assert split_time(text, TODAY) == (words, When(times=[[(20250000, 20259999), (20260000, 20269999)]]))


def test_months_in_a_row_are_those_of_every_year():
    for text in ("12月到2月", "12-2月"):
        words, when = split_time(text, TODAY)
        assert (words, {(20191200, 20200299), (20251200, 20260299)} <= set(when.times[0])) == ("", True)
    spans = split_time("5月和7月", TODAY)[1].times[0]
    assert {(20250500, 20250599), (20250700, 20250799)} <= set(spans) and (20250600, 20250699) not in spans
    assert (20250503, 20250503) in split_time("5月3日", TODAY)[1].times[0]


def test_a_month_without_a_year_means_that_month_of_every_year():
    words, when = split_time("12月的東京", TODAY)
    assert words == "東京"
    assert {(20191200, 20191299), (20251200, 20251299)} <= set(when.times[0])
