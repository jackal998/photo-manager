"""What a word can mean, without a network: jargon, nicknames, words with several meanings.

The list is made from Wiktionary (en.wiktionary.org, CC BY-SA 4.0) by build_meanings.py. It only offers
meanings. Which one is meant, if any, the user says.
"""
from __future__ import annotations

from dataclasses import dataclass
import lzma
from pathlib import Path

import numpy as np

DATA = Path(__file__).with_name("meanings.xz")
LONGEST = 8


@dataclass(frozen=True)
class Meaning:
    # The model reads English best, so this is what is looked for.
    english: str
    # Another name for it in Chinese, for the user to read; empty when the list has none.
    chinese: str
    # Where people say so: "tw", "cn", "hk"; empty for everywhere or unknown.
    where: str


class Meanings:
    """The list stays packed in one piece: as Python objects it would take ten times the memory."""

    def __init__(self, path: Path = DATA) -> None:
        self._lines = lzma.decompress(path.read_bytes()).split(b"\n\n", 1)[1]
        ends = np.flatnonzero(np.frombuffer(self._lines, np.uint8) == ord("\n"))
        self._starts = np.concatenate([[0], ends + 1]).astype(np.int32)

    def __len__(self) -> int:
        return len(self._starts) - 1

    def of(self, word: str) -> list[Meaning]:
        """The meanings of one word, those of Taiwan first."""
        found = self._line(word)
        if found.startswith("="):
            found = self._line(found[1:])
        return [Meaning(*one.split("|")) for one in found.split("\t")] if found else []

    def within(self, text: str) -> dict[str, list[Meaning]]:
        """The words of a text that the list knows.

        Looked for from the end, the longest first: Chinese puts the main word last, so 住日本 falls into 住 and 日本.
        """
        found, end = {}, len(text)
        while end > 1:
            for at in range(max(0, end - LONGEST), end - 1):
                if meanings := self.of(text[at:end]):
                    found[text[at:end]] = meanings
                    end = at + 1
                    break
            end -= 1
        return dict(reversed(found.items()))

    def words(self) -> list[str]:
        """The words that have meanings of their own, not those that are another way of writing one."""
        return [word.decode() for word, _, rest in (line.partition(b"\t") for line in self._lines.split(b"\n"))
                if rest and not rest.startswith(b"=")]

    def _line(self, word: str) -> str:
        key = word.encode()
        low, high = 0, len(self)
        while low < high:
            middle = (low + high) // 2
            start = self._starts[middle]
            line = self._lines[start:self._starts[middle + 1] - 1]
            here, _, rest = line.partition(b"\t")
            if here == key:
                return rest.decode()
            low, high = (middle + 1, high) if here < key else (low, middle)
        return ""
