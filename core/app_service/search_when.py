"""Takes the time out of a clue: dates, "last year", "3 days ago", "recent". What is left are its words.

Time is a small closed part of language, and photos have dates. So it is read by rules and never guessed
from what a picture looks like.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
import re

Span = tuple[int, int]  # first and last day, such as 20120503


@dataclass
class When:
    # A photo has to fit every one of these, and fits one by being in any of its spans.
    times: list[list[Span]] = field(default_factory=list)
    # The same, but said loosely ("around 2015"): a photo from outside loses a little, the more the further away it is.
    about: list[list[Span]] = field(default_factory=list)
    is_newest: bool = False


_DIGITS = {"一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_N = r"(\d{1,3}|[一二兩两三四五六七八九十])"
_UNITS = {"天": 1, "日": 1, "day": 1, "週": 7, "周": 7, "星期": 7, "禮拜": 7, "礼拜": 7, "week": 7,
          "月": 30, "個月": 30, "个月": 30, "month": 30, "年": 365, "year": 365}
_WEEK = r"(?:週|周|星期|禮拜|礼拜)"
_UNIT = r"\s?(天|日|週|周|星期|禮拜|礼拜|個月|个月|月|年)"
_UNIT_EN = r"\s?(day|week|month|year)s?"
_YEAR = r"((?:19|20)\d\d|民國\s?\d{1,3})"
# No letter or digit of the same word beside it: neither 1080p nor IMG_2012 is a year.
_ALONE, _END = r"(?<![0-9A-Za-z_.\-/])", r"(?![0-9A-Za-z_]|[\-/.]\d)"
_MONTHS = "january february march april may june july august september october november december".split()


def split_time(text: str, today: date | None = None) -> tuple[str, When]:
    today, when = today or date.today(), When()
    for pattern, read in _RULES:
        def take(found: re.Match, read=read) -> str:
            spans = read(found, today)
            if spans is None:
                return found[0]
            loose = _LOOSE_BEFORE.search(found.string[:found.start()]) or _LOOSE_AFTER.match(found.string[found.end():])
            (when.about if loose else when.times).append(spans)
            return "\1" if loose else "\0"
        text = pattern.sub(take, text)
    text = re.sub(rf"(?:{_LOOSE_BEFORE.pattern[:-1]})?\x01(?:{_LOOSE_AFTER.pattern})?", "\0", text, flags=re.IGNORECASE)
    kept = _RECENT.sub("\0", text)
    when.is_newest = kept != text
    # What tied the time to the words: "last year's", "最近的".
    words = re.sub(r"\s*\0(?:\s*(?:的|拍的|拍|'s)(?=\s|\0|$|[^\x00-\x7f]))?\s*", " ", kept)
    return " ".join(words.split()), when


def _day(day: date) -> int:
    return day.year * 10000 + day.month * 100 + day.day


def _back(today: date, days: int) -> date:
    return today - timedelta(days=min(days, today.toordinal() - 1))


def _number(text: str) -> int:
    return int(text) if text.isdigit() else _DIGITS[text]


def _year(text: str) -> int:
    return int(text) if text.isdigit() else 1911 + int(re.sub(r"\D", "", text))


def _date(found: re.Match, today: date) -> list[Span] | None:
    year, month, day = _year(found[1]), int(found[2] or 0), int(found[3] or 0)
    if year > today.year or month > 12 or day > 31 or (found[2] and not month) or (found[3] and not day):
        return None
    start = year * 10000 + month * 100 + day
    return [(start, start + (0 if day else 99 if month else 9999))]


def _years(found: re.Match, _today: date) -> list[Span]:
    first, last = sorted((_year(found[1]), _year(found[2])))
    return [(first * 10000, last * 10000 + 9999)]


def _month_of_any_year(month: int, today: date) -> list[Span] | None:
    if not 1 <= month <= 12:
        return None
    return [(year * 10000 + month * 100, year * 10000 + month * 100 + 99) for year in range(1900, today.year + 1)]


def _ago(found: re.Match, today: date) -> list[Span]:
    """"3 years ago" is that year, "3 days ago" that day."""
    count, days = _number(found[1]), _UNITS[found[2]]
    if days == 365:
        return _whole_year(today.year - count)
    if days == 30:
        return _whole_month(today, count)
    first = _back(today, count * days + (today.weekday() if days == 7 else 0))
    return [(_day(first), _day(first + timedelta(days=days - 1)))]


def _whole_year(year: int) -> list[Span]:
    return [(year * 10000, year * 10000 + 9999)]


def _whole_month(today: date, back: int) -> list[Span]:
    year, month = divmod(today.year * 12 + today.month - 1 - back, 12)
    return [(year * 10000 + (month + 1) * 100, year * 10000 + (month + 1) * 100 + 99)]


def _whole_week(today: date, back: int) -> list[Span]:
    first = _back(today, today.weekday() + 7 * back)
    return [(_day(first), _day(first + timedelta(days=6)))]


def _since(found: re.Match, today: date) -> list[Span]:
    return [(_day(_back(today, _number(found[1]) * _UNITS[found[2]])), _day(today))]


def _one_day(back: int) -> Callable:
    return lambda _, today: [(_day(_back(today, back)),) * 2]


_RULES: list[tuple[re.Pattern, Callable]] = [(re.compile(pattern, re.IGNORECASE), read) for pattern, read in (
    (rf"{_ALONE}{_YEAR}\s?年?\s?[-~–到至]\s?{_YEAR}(?:\s?年|{_END})", _years),
    (rf"{_ALONE}{_YEAR}(?:\s?年\s?|[-/.](?=\d))(\d{{1,2}})(?:\s?月\s?|[-/.](?=\d))(\d{{1,2}})(?:\s?[日號号]|{_END})", _date),
    (rf"{_ALONE}{_YEAR}(?:\s?年\s?|[-/.](?=\d))(\d{{1,2}})(?:\s?月|{_END})()", _date),
    (rf"{_ALONE}{_YEAR}(?:\s?年(?!級|级)|{_END})()()", _date),
    (rf"(?:最近|過去|过去|近)的?{_N}{_UNIT}[內内]?", _since),
    (rf"\b(?:last|past)\s{_N}{_UNIT_EN}\b", _since),
    (rf"{_N}{_UNIT}(?:以前|之前|前)", _ago),
    (rf"\b{_N}{_UNIT_EN}\sago\b", _ago),
    (r"大前年", lambda _, today: _whole_year(today.year - 3)),
    (r"前年", lambda _, today: _whole_year(today.year - 2)),
    (r"去年|\blast\syear\b", lambda _, today: _whole_year(today.year - 1)),
    (r"今年|\bthis\syear\b", lambda _, today: _whole_year(today.year)),
    (r"上[個个]?月|\blast\smonth\b", lambda _, today: _whole_month(today, 1)),
    (r"[這这本][個个]?月|\bthis\smonth\b", lambda _, today: _whole_month(today, 0)),
    (rf"上[個个]?{_WEEK}|\blast\sweek\b", lambda _, today: _whole_week(today, 1)),
    (rf"[這这本][個个]?{_WEEK}|\bthis\sweek\b", lambda _, today: _whole_week(today, 0)),
    (r"前天", _one_day(2)),
    (r"昨天|昨日|\byesterday\b", _one_day(1)),
    (r"今天|今日|\btoday\b", _one_day(0)),
    (r"(?<!\d)(\d{1,2})\s?月(?:份|(?!\s?\d))", lambda found, today: _month_of_any_year(int(found[1]), today)),
    (rf"\bin\s({'|'.join(_MONTHS)})\b", lambda found, today: _month_of_any_year(_MONTHS.index(found[1].lower()) + 1, today)),
)]
_LOOSE_BEFORE = re.compile(r"(?:大概|大約|大约|差不多|可能|好像|應該|应该|\b(?:around|about|circa|maybe|probably|roughly))\s*(?:是|在|\bin\b)?\s*$",
                           re.IGNORECASE)
_LOOSE_AFTER = re.compile(r"\s*的?(?:左右|前後|前后|上下|\bor so\b)", re.IGNORECASE)
_RECENT = re.compile(r"最近[幾几][天週周年]|最近[幾几][個个]月|最近|近期|近來|近来|最新|\b(?:most\s)?recent(?:ly)?\b|\blatest\b|\bnewest\b",
                     re.IGNORECASE)
