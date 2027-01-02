"""Takes the time out of a clue: dates, "last year", "3 days ago", "recent". What is left are its words.

Time is a small closed part of language, and photos have dates. So it is read by rules and never guessed
from what a picture looks like.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
import re

Span = tuple[int, int]  # first and last day, such as 20120503


@dataclass
class When:
    # A photo has to fit every one of these, and fits one by being in any of its spans. One clue gives one at most.
    times: list[list[Span]] = field(default_factory=list)
    # The same, but said loosely ("around 2015"): a photo from outside loses a little, the more the further away it is.
    about: list[list[Span]] = field(default_factory=list)
    is_newest: bool = False


# Each time that was found stands in the text as one of these signs until all are found.
_MARK = "[\ue000-\uf8ff]"
_BETWEEN_LINES = "\1"  # nothing below reads across it
_DIGITS = {"一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_COUNTS = r"(?:\d{1,3}|[二兩两三四五六七八九]?十[一二三四五六七八九]?|[一二兩两三四五六七八九])"
# The whole number and not its end: 十二年前 is not two years ago, and 數十年前 is no number.
_N = rf"(?<![\d.一二兩两三四五六七八九十百千數数幾几第])({_COUNTS})"
_UNITS = {"天": 1, "日": 1, "day": 1, "週": 7, "周": 7, "星期": 7, "禮拜": 7, "礼拜": 7, "week": 7,
          "月": 30, "個月": 30, "个月": 30, "month": 30, "年": 365, "year": 365}
_WEEK = r"(?:週|周|星期|禮拜|礼拜)"
_UNIT = r"\s?(天|日|週|周|星期|禮拜|礼拜|個月|个月|月|年)"
_UNIT_EN = r"\s?(day|week|month|year)s?"
_YEAR = rf"((?:19|20)\d\d|民國\s?(?:[一二]?百[零〇]?[一二三四五六七八九十]{{0,3}}|{_COUNTS}))"
# No letter or digit of the same word beside it: neither 1080p nor IMG_2012 is a year.
_ALONE, _END = r"(?<![0-9A-Za-z_.\-/])", r"(?![0-9A-Za-z_]|[\-/.]\d)"
# Chinese puts no space between words. These short ones are also the end of one word and the beginning of the next (日本|周遊,
# 晚上|月亮), so they count only where a word can begin, and not before a sign that makes another word of them.
_FREE = r"(?:(?<![\u4e00-\u9fff])|(?<=[的在是和與与跟或我們们]))"
_FROM = r"(?:[從从]\s?|\bfrom\s)?"
_MONTH = r"月(?![亮光台臺球餅饼色子老曆历經经季圓圆夜])"
# 年 that begins a word of its own: 過去年輕時 is not last year.
_OF_YEAR = r"年(?![輕轻紀纪級级齡龄]|代(?!表))"
_WEEKDAY = r"(?:([一二三四五六](?![個个起次樣样直人張张場场手度])|天(?![氣气空])|末|日(?!本))|(?![遊游圍围邊边遭年歲岁]))"
_MONTHS = "january february march april may june july august september october november december".split()
_LAST = 99999999


@dataclass(frozen=True)
class _Found:
    spans: list[Span]
    is_yearly: bool = False  # such as "in May", of whatever year


def split_time(text: str, today: date | None = None) -> tuple[str, When]:
    words, when = split_times([text], today)
    return words[0], when


def split_times(lines: Sequence[str], today: date | None = None) -> tuple[list[str], When]:
    """The words of each line, and the time that all lines mean together.

    Of several times, those that can be true together all have to be (2015 and May), and of the others any."""
    today, found = today or date.today(), []

    def mark(what: _Found) -> str:
        found.append(what)
        return chr(0xE000 + len(found) - 1)

    def of(sign: str) -> _Found:
        return found[ord(sign) - 0xE000]

    def each(rule: re.Pattern, text: str, change: Callable[[re.Match], str]) -> str:
        """Until nothing changes any more: 5月、6月、7月."""
        while (changed := rule.sub(change, text)) != text:
            text = changed
        return text

    text = _BETWEEN_LINES.join(re.sub(f"{_MARK}|[\0{_BETWEEN_LINES}]", "", line) for line in lines)
    text = each(_SHORT_DAYS, _SHORT_MONTHS.sub(r"\1月\2", text), lambda match: match.expand(r"\1月\2日\3\1月\4日"))
    for pattern, read in _RULES:
        text = pattern.sub(lambda match, read=read: mark(read(match, today)) if read(match, today) else match[0], text)
    text = each(_MONTH_BESIDE, text, lambda match: mark(_named_month(match[1], today)) if match[1] else
                match[2] + match[3] + mark(_named_month(match[4], today)) if of(match[2]).is_yearly else match[0])
    text = each(_YEARS_BEHIND, text, lambda match: match[1] + match[2] + mark(_either(of(match[3]), of(match[4])))
                if of(match[1]).is_yearly and _are_years(of(match[3])) and _are_years(of(match[4])) else match[0])
    for rule, join in _OF_NEXT:  # 5月到7月 2015: the year behind the last is that of both
        text = each(rule, text, lambda match, join=join: mark(join(of(match[1]), of(match[2])))
                    if of(match[1]).is_yearly and of(match[2]).is_yearly and not of(match[3]).is_yearly else match[0])
    text = _MONTH_OF_YEAR.sub(lambda match: mark(both) if (both := _both(of(match[1]), of(match[2]))) else match[0], text)
    for rule in _RANGES:
        text = rule.sub(lambda match: mark(_through(of(match[1]), of(match[2]))), text)
    for rule, which in _OPEN:
        text = rule.sub(lambda match, which=which: mark(_open(of(match[1]), which, today)), text)
    text = each(_EITHER, text, lambda match: mark(_either(of(match[1]), of(match[2]))))

    strict, loose = [], []

    def take(match: re.Match) -> str:
        (loose if match[1] or match[3] else strict).extend(of(sign) for sign in match[2] if not sign.isspace())
        return "\0"

    text = _TIMES.sub(take, text)
    kept = _RECENT.sub("\0", text)
    # What tied the time to the words: "last year's", "最近的".
    words = re.sub(r"\s*\0(?:\s*(?:拍?的|'s|拍(?![\u4e00-\u9fff]))(?=\s|\0|$|[^\x02-\x7f]))?\s*", " ", kept)
    return [" ".join(line.split()) for line in words.split(_BETWEEN_LINES)], When(_together(strict), _together(loose), kept != text)


def _together(found: list[_Found]) -> list[list[Span]]:
    if not found:
        return []
    # A year first, and then the month in it.
    now, *others = sorted(found, key=lambda one: one.is_yearly)
    for one in others:
        now = _both(now, one) or _either(now, one)
    return [now.spans]


def _both(one: _Found, other: _Found) -> _Found | None:
    spans = _common(one.spans, other.spans)
    return _Found(spans, one.is_yearly and other.is_yearly) if spans else None


def _either(one: _Found, other: _Found) -> _Found:
    """One of two times. A month without a year is of the year beside it: 2015年5月和7月."""
    if one.is_yearly == other.is_yearly:
        return _Found(one.spans + other.spans, one.is_yearly)
    if both := _both(one, other):
        return both
    yearly, dated = (one, other) if one.is_yearly else (other, one)
    return _Found(dated.spans + [(start, end) for start, end in yearly.spans if any(
        first // 10000 <= start // 10000 <= last // 10000 for first, last in dated.spans)])


def _are_years(found: _Found) -> bool:
    return not any(start % 10000 or end % 10000 != 9999 for start, end in found.spans)


def _open(found: _Found, which: str, today: date) -> _Found:
    """From a time on, up to its end, or only before it. Of a time of every year it is the rest of that year."""
    if which == "up to now":
        begun = [span for span in found.spans if span[0] <= _day(today)]
        return _Found([(begun[-1][0], _LAST)]) if found.is_yearly and begun else _open(found, "since", today)
    def span(first: int, last: int) -> Span:
        start, end = (first // 10000 * 10000, first // 10000 * 10000 + 9999) if found.is_yearly else (1, _LAST)
        return {"since": (first, end), "until": (start, last), "before": (start, first - 1)}[which]
    return _Found([span(first, last) for first, last in found.spans], found.is_yearly)


def _common(some: list[Span], others: list[Span]) -> list[Span]:
    return [(max(a, c), min(b, d)) for a, b in some for c, d in others if max(a, c) <= min(b, d)]


def _through(start: _Found, end: _Found) -> _Found:
    """From one time to another: 2014年12月至2015年2月, and 12月到2月 of every winter."""
    def spans(start: _Found, end: _Found) -> list[Span]:
        return [(first, last) for first, _ in start.spans
                for last in [next((to for at, to in end.spans if at >= first), _LAST if start.is_yearly else None)] if last]
    return _Found(spans(start, end) or spans(end, start) or start.spans + end.spans, start.is_yearly and end.is_yearly)


def _day(day: date) -> int:
    return day.year * 10000 + day.month * 100 + day.day


def _back(today: date, days: int) -> date:
    return today - timedelta(days=min(days, today.toordinal() - 1))


def _number(text: str) -> int:
    if text.isdigit():
        return int(text)
    hundreds, hundred, rest = text.rpartition("百")
    tens, ten, ones = rest.strip("零〇").rpartition("十")
    return (_DIGITS.get(hundreds, 1) * 100 if hundred else 0) + (_DIGITS.get(tens, 1) * 10 if ten else 0) + _DIGITS.get(ones, 0)


def _year(text: str) -> int:
    return int(text) if text.isdigit() else 1911 + _number(text.removeprefix("民國").strip())


def _date(found: re.Match, today: date) -> _Found | None:
    year, month, day = _year(found[1]), int(found[2] or 0), int(found[3] or 0)
    if year > today.year or month > 12 or day > 31 or (found[2] and not month) or (found[3] and not day):
        return None
    start = year * 10000 + month * 100 + day
    return _Found([(start, start + (0 if day else 99 if month else 9999))])


def _years(found: re.Match, _today: date) -> _Found:
    first, last = sorted((_year(found[1]), _year(found[2])))
    return _Found([(first * 10000, last * 10000 + 9999)])


def _of_any_year(month: int, day: int, today: date) -> _Found | None:
    if not 1 <= month <= 12 or day > 31:
        return None
    return _Found([(start, start + (0 if day else 99)) for year in range(1900, today.year + 1)
                   for start in [year * 10000 + month * 100 + day]], is_yearly=True)


def _named_month(name: str, today: date) -> _Found:
    found = _of_any_year(_MONTHS.index(name.lower()) + 1, 0, today)
    assert found is not None
    return found


def _ago(found: re.Match, today: date) -> _Found:
    """"3 years ago" is that year, "3 days ago" that day."""
    count, days = _number(found[1]), _UNITS[found[2].lower()]
    if days == 365:
        return _whole_year(today.year - count)
    if days == 30:
        return _whole_month(today, count)
    return _whole_week(today, count) if days == 7 else _one_day(today, count)


def _whole_year(year: int) -> _Found:
    return _Found([(year * 10000, year * 10000 + 9999)])


def _whole_month(today: date, back: int) -> _Found:
    year, month = divmod(today.year * 12 + today.month - 1 - back, 12)
    return _Found([(year * 10000 + (month + 1) * 100, year * 10000 + (month + 1) * 100 + 99)])


def _whole_week(today: date, back: int, weekday: str | None = None) -> _Found:
    first = _back(today, today.weekday() + 7 * back)
    at, last = {None: (0, 6), "末": (5, 6), "天": (6, 6), "日": (6, 6)}.get(weekday) or (_DIGITS[weekday] - 1,) * 2
    return _Found([(_day(first + timedelta(days=at)), _day(first + timedelta(days=last)))])


def _one_day(today: date, back: int) -> _Found:
    return _Found([(_day(_back(today, back)),) * 2])


def _since(found: re.Match, today: date) -> _Found:
    return _Found([(_day(_back(today, _number(found[1]) * _UNITS[found[2].lower()])), _day(today))])


_RULES: list[tuple[re.Pattern, Callable[[re.Match, date], _Found | None]]] = [
    (re.compile(pattern, re.IGNORECASE), read) for pattern, read in (
        (rf"{_FROM}{_ALONE}{_YEAR}\s?年?\s?[-~～–到至]\s?{_YEAR}(?:\s?年|{_END})", _years),
        (rf"{_ALONE}{_YEAR}(?:\s?年\s?|[-/.](?=\d))(\d{{1,2}})(?:\s?月\s?|[-/.](?=\d))(\d{{1,2}})(?:\s?[日號号]|{_END}(?!\s?月))", _date),
        (rf"{_ALONE}{_YEAR}(?:\s?年\s?|[-/.](?=\d))(\d{{1,2}})(?:\s?月|{_END})()", _date),
        (rf"{_ALONE}{_YEAR}(?!\s?年[級级])(?:\s?年|{_END})()()", _date),
        # 三天兩夜 is how long a journey takes, and no time.
        (rf"(?:最近|過去|过去|{_FREE}近)的?{_N}{_UNIT}[內内]?(?!\s?{_COUNTS}\s?[夜晚])", _since),
        (rf"\b(?:last|past)\s{_N}{_UNIT_EN}\b", _since),
        # 5月前 is before May.
        (rf"{_N}(?!\s?月){_UNIT}(?:以前|之前|前(?![後后](?:\s|$|的)))", _ago),
        (rf"\b{_N}{_UNIT_EN}\sago\b", _ago),
        (rf"大前{_OF_YEAR}", lambda _, today: _whole_year(today.year - 3)),
        (rf"(?<![目以之從从先])前{_OF_YEAR}", lambda _, today: _whole_year(today.year - 2)),
        (rf"去{_OF_YEAR}|\blast\syear\b", lambda _, today: _whole_year(today.year - 1)),
        (rf"今{_OF_YEAR}|\bthis\syear\b", lambda _, today: _whole_year(today.year)),
        (rf"(上+)[個个]{_MONTH}", lambda found, today: _whole_month(today, len(found[1]))),
        (rf"{_FREE}(上+){_MONTH}", lambda found, today: _whole_month(today, len(found[1]))),
        (r"\blast\smonth\b", lambda _, today: _whole_month(today, 1)),
        (rf"[這这][個个]{_MONTH}|[這这]{_MONTH}|{_FREE}本{_MONTH}|\bthis\smonth\b", lambda _, today: _whole_month(today, 0)),
        (rf"(上+)[個个]{_WEEK}{_WEEKDAY}", lambda found, today: _whole_week(today, len(found[1]), found[2])),
        (rf"{_FREE}(上+){_WEEK}{_WEEKDAY}", lambda found, today: _whole_week(today, len(found[1]), found[2])),
        (r"\blast\sweek\b", lambda _, today: _whole_week(today, 1)),
        (rf"[這这][個个]?{_WEEK}{_WEEKDAY}", lambda found, today: _whole_week(today, 0, found[1])),
        (rf"{_FREE}本{_WEEK}{_WEEKDAY}|\bthis\sweek\b", lambda found, today: _whole_week(today, 0, found[1])),
        (r"大前天", lambda _, today: _one_day(today, 3)),
        (r"(?<![目以之從从先])前天(?![氣气空色])", lambda _, today: _one_day(today, 2)),
        (r"昨(?:[天晚夜]|日(?!本))|\byesterday\b", lambda _, today: _one_day(today, 1)),
        (r"今(?:天(?!氣|气)|[早晚]|日(?!本))|\btoday\b", lambda _, today: _one_day(today, 0)),
        (r"(?<!\d)(\d{1,2})\s?月\s?(\d{1,2})\s?[日號号]", lambda found, today: _of_any_year(int(found[1]), int(found[2]), today)),
        (r"(?<!\d)(\d{1,2})\s?月(?:份|(?!\s?\d))", lambda found, today: _of_any_year(int(found[1]), 0, today)),
        (rf"\b(?:in\s)?({'|'.join(_MONTHS)})\s(?={_MARK})", lambda found, today: _named_month(found[1], today)),
        (rf"\bin\s({'|'.join(_MONTHS)})\b", lambda found, today: _named_month(found[1], today)),
    )]
# "May" is a word too, so the name of a month counts only beside another time: May to July 2015, in May or June.
_MONTH_BESIDE = re.compile(
    rf"\b({'|'.join(_MONTHS)})(?=\s*(?:[-–,&]|\b(?:to|until|and|or)\b)\s*{_MARK})"
    rf"|({_MARK})(\s*(?:[-–,&]|\b(?:to|until|and|or)\b)\s*)({'|'.join(_MONTHS)})\b", re.IGNORECASE)
_AND = "和跟與与及、"
# 3-5月, and 5月3日到5日: what the two have in common is said once.
_SHORT_MONTHS = re.compile(rf"(?<![\d\-/.])(\d{{1,2}})\s?([-~～–到至{_AND}])\s?(?=\d{{1,2}}\s?月)")
_SHORT_DAYS = re.compile(
    rf"(?<!\d)(\d{{1,2}})\s?月\s?(\d{{1,2}})\s?[日號号]?\s?([-~～–到至{_AND}])\s?(\d{{1,2}})\s?[日號号]")
_MONTH_OF_YEAR = re.compile(rf"({_MARK})\s*({_MARK})")
_RANGES = [re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"{_FROM}({_MARK})\s*(?:[-~～–到至]|\b(?:to|until)\b)\s*({_MARK})", rf"\bbetween\s({_MARK})\s+and\s({_MARK})")]
# One sign alone can also begin a word, as in 2015年前門, so it has to be the last one or to belong to the photo.
_ALONE_BEHIND = r"(?=\s|$|[的拍]|[^\u4e00-\u9fff])"
_OPEN = [(re.compile(pattern, re.IGNORECASE), which) for pattern, which in (
    (rf"({_MARK})\s?(?:[以之]前|前{_ALONE_BEHIND}|(?:and|or)\s(?:before|earlier|older)\b)", "until"),
    (rf"\buntil\s({_MARK})", "until"),
    (rf"{_FROM}({_MARK})\s?(?:以[來来]|[至迄]今|到(?:現在|现在|目前)|(?:to|until|till)\snow\b)", "up to now"),
    (rf"{_FROM}({_MARK})\s?(?:[以之][後后]|[後后起]{_ALONE_BEHIND}|onwards?\b|(?:and|or)\s(?:after|later|newer)\b)", "since"),
    (rf"\b(?:since|after)\s({_MARK})", "since"),
    (rf"\bbefore\s({_MARK})", "before"))]
_OR = rf"\s*(?:[{_AND}，,/&]|或者|或是|或|還是|还是|\b(?:and|or)\b)\s*"
_EITHER = re.compile(rf"({_MARK}){_OR}({_MARK})", re.IGNORECASE)
_YEARS_BEHIND = re.compile(rf"({_MARK})(\s*)({_MARK}){_OR}({_MARK})", re.IGNORECASE)
_OF_NEXT = [(re.compile(rf"{rule.pattern}(?=\s*({_MARK}))", re.IGNORECASE), join)
            for rule, join in (*((rule, _through) for rule in _RANGES), (_EITHER, _either))]
_TIMES = re.compile(
    rf"((?:大概|大約|大约|{_FREE}[約约]|差不多|可能|好像|應該|应该|\b(?:around|about|circa|maybe|probably|roughly))\s*(?:是|在|\bin\b)?\s*)?"
    rf"({_MARK}(?:\s*{_MARK})*)"
    r"(\s*的?(?:左右|前後|前后|上下|\bor so\b))?", re.IGNORECASE)
_RECENT = re.compile(r"最近[幾几][天週周年]|最近[幾几][個个]月|最近|近期|近來|近来|最新|\b(?:most\s)?recent(?:ly)?\b|\blatest\b|\bnewest\b",
                     re.IGNORECASE)
