"""How much the letters in a photo say for it, when somebody searches.

A photo gains only by words that are written in it. A word gains the more, the fewer photos have it, and the larger its part of
all that is written there: a name on a sign tells what the photo is about, one word in a page of text does not. But when several
of the typed words are in the same page, it is most likely the one that is meant.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import re

import numpy as np

# How often a word that is written in a wanted photo is the word that was typed: most people say what a photo shows. Between
# 0.05 and 0.6 it makes no difference for names (docs/library/search.md).
_WRITTEN = 0.3
# What a page of text counts at most in which all of several typed words are, however long it is.
_ALL_IN_IT = 0.5
# A word is in a picture when more than this part of it was read: a letter at its end may be misread.
_READ = 0.5
# A shorter word in Latin letters is part of too many others, and has to stand alone.
_SHORT = 5
_END = "\0"  # of a text, where many are one
_NO_SIGN = re.compile(r"[^\w\n\0]+|_")  # the lines stay apart
_NO_LATIN = re.compile(r"(?:[^a-z0-9&'.\-\0]|(?<![a-z0-9&'.\-])[&'.\-])+")
_WORD = re.compile(r"[a-z0-9][a-z0-9&'.\-]*|[^\W\d_a-z]+")


class Lettered:
    def __init__(self, texts: Mapping[int, str], n_photos: int, plain: Callable[[str], str] = str.casefold) -> None:
        """``texts``: what is written in which photo. ``plain`` makes small letters, and one way of writing for signs with several."""
        self._plain, self._n = plain, n_photos
        self._photos = np.array(list(texts), np.int64)
        # All at once: one by one they take half a second, and the first answer waits for it.
        whole = plain(_END.join(text.replace(_END, " ") for text in texts.values()))
        self._signs = _Joined(_NO_SIGN.sub("", whole))
        # Each word stands between two line ends of its own, also the first and the last of a text.
        words = _NO_SIGN.sub("", _NO_LATIN.sub("\n", whole)).replace("\n", "\n\n").replace(_END, f"\n{_END}\n")
        self._words = _Joined(f"\n{words}\n")
        self._length = np.maximum(1, self._signs.lengths)

    def told(self, lines: Sequence[str]) -> np.ndarray:
        """What to add for each photo when this was typed."""
        told = np.zeros(self._n, np.float32)
        words = list(dict.fromkeys(word for line in lines for word in _WORD.findall(self._plain(line)) if _pieces(word)))
        if not len(self._photos) or not words:
            return told
        found = [self._find(word) for word in words]
        others = sum((share > _READ).astype(int) for share, _ in found) - 1
        at_least = _ALL_IN_IT * (np.maximum(others, 0) / max(1, len(words) - 1)) ** 2
        for share, part_of_text in found:
            share = np.where(share > _READ, share, 0)
            for part in np.unique(share[share > 0]):
                at = share == part
                likely = _WRITTEN * part * np.maximum(part_of_text[at], at_least[at])
                told[self._photos[at]] += np.log(1 - likely + likely * self._n / (share >= part).sum())
        return told

    def _find(self, word: str) -> tuple[np.ndarray, np.ndarray]:
        """How much of the word is written in each picture, and how much of what is written there is this word."""
        pieces = _pieces(word)
        joined = self._words if word.isascii() and len(pieces[0]) < _SHORT else self._signs
        times = np.stack([joined.count(f"\n{piece}\n" if joined is self._words else piece) for piece in pieces])
        has = times > 0
        rare = np.log((len(self._photos) + 1) / (has.sum(axis=1) + 1))[:, None] + 1e-9
        whole = np.maximum(1, times.min(axis=0))
        return (has * rare).sum(axis=0) / rare.sum(), np.minimum(1, whole * len(_NO_SIGN.sub("", word)) / self._length)


class _Joined:
    """Many texts as one: a search through 12,000 short ones takes ten times as long."""

    def __init__(self, text: str) -> None:
        """Each ends with :data:`_END`, but the last."""
        self._text = text
        self.lengths = np.array([len(one) for one in text.split(_END)])
        self._ends = np.cumsum(self.lengths + 1)

    def count(self, piece: str) -> np.ndarray:
        """How often it is in each text."""
        places, at = [], self._text.find(piece)
        while at >= 0:
            places.append(at)
            at = self._text.find(piece, at + 1)
        return np.bincount(np.searchsorted(self._ends, places, side="right"), minlength=len(self._ends))


def _pieces(word: str) -> list[str]:
    """A whole word in Latin letters, and every two signs that stand together in other writings. One sign alone is in too many."""
    signs = _NO_SIGN.sub("", word)
    if signs.isascii():
        return [signs] if len(signs) > 1 else []
    return list(dict.fromkeys(signs[at:at + 2] for at in range(len(signs) - 1)))
