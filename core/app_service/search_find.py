"""Answers a search: what was typed and picked goes in, groups of photos come out, the best first.

What is compared lies in memory, 300 MB for 31,000 photos. It is read when somebody is about to search, and given back when
nobody has searched for a while.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
import threading
import time
from typing import Any, NamedTuple

from loguru import logger

from core.app_service.search_rank import Clue, Ranking
from core.app_service.search_when import split_times
from infrastructure.letters import Letters
from infrastructure.library import Library
from infrastructure.places import Place, Places
from infrastructure.search_model import SearchModel
from infrastructure.traces import Traces

# Photos sent at once. The page asks for the next ones as the user comes near the end, down to the last.
_SHOWN = 120
# How many photos from around the time of the picked ones stand in a row of their own.
_AROUND = 12
# While the photos are still being looked at, those that were added are taken in so often.
_LOOK_AGAIN_S = 30.0
# And on a slow or busy computer less often: that many times as long as it took.
_REST = 20
_KEPT_S = 15 * 60.0


@dataclass(frozen=True)
class Asked:
    said: Sequence[str] = ()  # each line that was typed
    # Each the photo that was picked, then those that look nearly the same and that the page showed as one with it.
    right: Sequence[Sequence[int]] = ()
    wrong: Sequence[Sequence[int]] = ()
    let_go: Sequence[int] = ()  # photos that were picked, and that the user took out again
    colour: str = ""
    kind: str = ""  # only photos or only videos, see search_rank.py
    # What the user decided about a place: only from there, or not only.
    places: dict[str, bool] = field(default_factory=dict)
    year: int = 0  # only photos of this year, whatever times were typed; 0: of any
    days: Sequence[int] = ()  # only photos of these days, such as 20120503
    # The user is not sure of the time: photos from shortly before and after it are wanted too.
    is_loose: bool = False
    start: int = 0


class _Answer(NamedTuple):
    """What the next photos for the same question are taken from: otherwise some would come twice and others never, for photos are
    added all the time while they are looked at."""

    asked: Asked
    ranked: list[int]
    around: list[list[int]]
    minutes: list[list[int]]  # of each photo in "around"


class Finder:
    def __init__(self, library: Library, traces: Traces, letters: Letters, model: SearchModel) -> None:
        self._library, self._traces, self._letters, self._model = library, traces, letters, model
        self._places: Places | None = None
        self._ranking: Ranking | None = None
        self._made_of: tuple[int, tuple[int, int, int], int] | None = None
        self._last: _Answer | None = None
        self._asked_at = 0.0
        self._making, self._starting = threading.Lock(), threading.Lock()
        self._wake = threading.Event()
        self._is_ending = False
        self._thread: threading.Thread | None = None

    def prepare(self) -> None:
        """Somebody is about to search: read everything now, so that the first answer comes at once."""
        with self._starting:
            self._asked_at = time.monotonic()
            if not self._is_ending and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._keep_ready, name="search", daemon=True)
                self._thread.start()

    def end(self) -> None:
        self._is_ending = True
        self._wake.set()

    def find(self, asked: Asked) -> dict[str, Any]:
        self.prepare()
        ranking = self._ranking or self._make()
        places = self._places
        assert places is not None
        clue, found_places, is_timed = self._understand(asked, ranking, places)
        done = {photo for group in (*asked.right, *asked.wrong) for photo in group}
        question, last = replace(asked, start=0), self._last
        if not asked.start or last is None or last.asked != question:
            ranked = ranking.rank(clue)
            minutes = ranking.around((photo for group in asked.right for photo in group), ranked, done.union(asked.let_go))
            around, _ = ranking.moments(list(minutes), _AROUND, done, clue.wrong)
            self._last = last = _Answer(question, ranked, around, [[minutes[photo] for photo in group] for group in around])
        _, ranked, around, minutes_apart = last
        # What stands in the row of photos from the same time does not come a second time below it.
        done.update(photo for group in around for photo in group)
        groups, then = ranking.moments(ranked, _SHOWN, done, clue.wrong, asked.start, set(asked.let_go))

        bound = [place for place in found_places if place.is_strict]
        unknown = ranking.unknown_place(bound) if bound else set()
        days = ranking.days_of(clue.right)
        return {
            "groups": groups, "next": then, "left": len(ranked), "all": len(ranking),
            "around": around, "minutes": minutes_apart,
            "places": [{"name": place.name, "only": place.is_strict, "photos": int(ranking.taken_in(place)[0].sum())}
                       for place in found_places],
            "unknown_place": [photo for group in groups for photo in group if photo in unknown],
            "is_timed": is_timed, "is_newest": clue.is_newest,
            # A time that is meant exactly leaves them out. "Recent" only puts them behind the others.
            "undated_out": ranking.undated() if clue.times else 0,
            "undated_last": ranking.undated(ranked) if clue.is_newest else 0,
            "days": days, "on_days": ranking.taken_on(days),
        }

    def _understand(self, asked: Asked, ranking: Ranking, places: Places) -> tuple[Clue, list[Place], bool]:
        lines, when = split_times(asked.said)
        if asked.year:  # with what was typed, and not one of several that will do
            when.times.append([(asked.year * 10000, asked.year * 10000 + 9999)])
        times, about = ([], when.times + when.about) if asked.is_loose else (when.times, when.about)
        names, found = [], []
        for words in lines:
            words, here = places.named(words, lambda place: ranking.taken_in(place)[0].any(), asked.places)
            found += here
            names += [words] if words else []
        is_timed = bool(times or about)
        if asked.days:
            times.append([(day, day) for day in asked.days])
        return Clue(
            sentence=self._model.sentence(" ".join(names)) if names else None, names=names, times=times, about=about,
            is_newest=when.is_newest, right=[group[0] for group in asked.right], wrong=[group[0] for group in asked.wrong],
            colour=asked.colour, kind=asked.kind, places=[(place, self._model.sentence(place.name)) for place in found]), found, is_timed

    # --- In the background -----------------------------------------------------------------

    def _keep_ready(self) -> None:
        # At the same time as the photos: the first question needs both.
        threading.Thread(target=self._try, args=(self._model.be_ready_for_sentences,), name="search words", daemon=True).start()
        while not self._is_ending:
            began = time.monotonic()
            self._try(self._take_in_what_is_new)
            self._wake.wait(max(_LOOK_AGAIN_S, _REST * (time.monotonic() - began)))
            with self._starting:
                if time.monotonic() - self._asked_at > _KEPT_S:
                    self._ranking = self._last = None
                    self._model.let_go_of_sentences()
                    self._thread = None
                    return

    def _try(self, work: Callable[[], None]) -> None:
        try:
            work()
        except Exception as error:  # noqa: BLE001 - the next question tries again, and tells the page
            logger.warning("The search is not ready: {!r}", error)

    def _take_in_what_is_new(self) -> None:
        if self._ranking is None or self._made_of != self._now():
            self._make(is_again=True).be_ready_for_picks()

    def _now(self) -> tuple[int, tuple[int, int, int], int]:
        """Another one when there is something new to compare."""
        return self._library.changes(), self._traces.looked(), self._letters.last()

    def _make(self, is_again: bool = False) -> Ranking:
        with self._making:
            if self._ranking is None or is_again:
                now = self._now()
                self._places = self._places or Places()
                self._ranking = Ranking(self._library.facts_of_all(), self._traces.all(), self._places, self._letters.all())
                self._made_of = now
            return self._ranking
