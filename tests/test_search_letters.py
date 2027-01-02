"""What the letters in the photos say for them, on made-up texts."""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from core.app_service.search_letters import Lettered

_PAGE = "\n".join(f"第{number}條 本會會員應遵守章程" for number in range(40))


def _told(texts: dict[int, str], *lines: str, n: int = 1000, same: Sequence[str] = ()) -> np.ndarray:
    return Lettered(texts, n, lambda text: text.casefold().translate(str.maketrans(*same) if same else {})).told(lines)


def test_only_a_photo_with_the_word_gains_and_all_others_stay() -> None:
    told = _told({3: "山田食堂", 5: "高田馬場", 7: ""}, "山田食堂")
    assert told[3] > 3
    assert np.flatnonzero(told).tolist() == [3]


def test_a_sign_says_more_than_the_same_word_in_a_page_of_text() -> None:
    told = _told({1: "山田食堂", 2: f"{_PAGE}\n山田食堂\n{_PAGE}"}, "山田食堂")
    assert told[1] > told[2] + 2 and told[2] > 0


def test_one_word_of_several_in_a_page_says_little_and_all_of_them_say_much() -> None:
    """Catches: a page of text that has one ordinary word of the clue stands before the photos that show all of it."""
    told = _told({1: f"{_PAGE}\n海邊", 2: f"{_PAGE}\n海邊\n散步\n黃昏"}, "海邊", "散步", "黃昏")
    assert told[1] < 1.5 < 6 < told[2]


def test_a_rare_word_says_more_than_one_that_is_everywhere() -> None:
    often = dict.fromkeys(range(200), "出口")
    assert _told({**often, 300: "山田"}, "山田")[300] > 2 + _told(often, "出口")[0]


@pytest.mark.parametrize(("text", "typed", "is_in_it"), [
    ("LEGOLAND", "legoland", True),
    ("the exit of the station", "exit", True),
    ("exit", "exit", True),
    ("exit here", "exit", True),
    ("the exit", "exit", True),
    ("exited at last", "exit", False),  # a short word stands alone
    ("7-ELEVEN", "7-Eleven", True),
    ("臺北車站", "台北", True),  # one way of writing for both
    ("山田食室", "山田食堂", True),  # a sign at the end was misread
    ("車站", "火車站", False),
    ("火\n車站", "火車站", False),  # not across two lines
    ("東京 大阪", "東京大阪", True),
    ("人人人", "人", False),  # one sign alone is in too many
])
def test_when_a_word_counts_as_written(text: str, typed: str, is_in_it: bool) -> None:
    others = dict.fromkeys(range(1, 100), "別的字")
    assert bool(_told({0: text, **others}, typed, same=("臺", "台"))[0] > 0) is is_in_it


def test_words_of_one_line_are_heard_one_by_one() -> None:
    told = _told({1: "山田食堂"}, "山田食堂 晚餐 2019")
    assert told[1] > 2


@pytest.mark.parametrize("lines", [[], ["!?"], ["山"], ["不在任何照片"]])
def test_what_is_written_nowhere_changes_nothing(lines: list[str]) -> None:
    assert not _told({1: "山田食堂"}, *lines).any()
    assert not _told({}, *lines).any()
