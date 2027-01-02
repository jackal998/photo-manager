"""Looks at every photo once with the search model, in the background, the newest first.

It opens no photo: it looks at the small pictures that are there already (``core/app_service/library_pictures.py``). First at
each one as a whole, so that all can be found soon, then once more at its parts, for what is small in it, or at some moments
from the course of a video. It can be paused,
stands back while a scan runs or small pictures are made, and goes on after a restart where it was.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
import io
import os
import sqlite3
import threading

from loguru import logger
import numpy as np
from PIL import Image

from core.app_service.library_pictures import FULL, PAUSED, READY, WAITING, WORKING, stand_back
from infrastructure.library import Library, NewerLibrary
from infrastructure.made_file import DiskFull
from infrastructure.made_pictures import MadePictures
from infrastructure.model_files import PICTURES, ModelFiles
from infrastructure.search_model import SearchModel
from infrastructure.traces import PARTS, WHOLE, Trace, Traces

COLOURS = ("red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "brown", "black", "grey", "white")
# Left and top of each part, as a share of the picture: the four corners and the middle.
_PART_SIDE = 0.6
_PARTS = ((0, 0), (0.4, 0), (0, 0.4), (0.4, 0.4), (0.2, 0.2))
# Each looks at one picture on one core. They only get what others leave, and one core stays free for the rest of the app.
AT_ONCE = max(1, (os.cpu_count() or 2) - 1)
# So many are kept at once, and lost at most when the computer stops.
_TOGETHER = 32
_STAND_BACK_S = 2.0
_LOOK_AGAIN_S = 300.0


class TraceMaker:
    def __init__(
        self, library: Library, pictures: MadePictures, traces: Traces, files: ModelFiles, model: SearchModel,
        is_busy: Callable[[], bool] = lambda: False, others_first: Callable[[], bool] = lambda: False,
        tell: Callable[[], None] = lambda: None,
    ) -> None:
        """``others_first``: something brings more than the parts of the photos, which wait for it. ``tell`` is called when all
        can be found."""
        self._others_first, self._tell, self._has_seen_all = others_first, tell, False
        self._bad: set[str] = set()  # cannot be looked at
        self._library, self._pictures, self._traces = library, pictures, traces
        self._files, self._model, self._is_busy = files, model, is_busy
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._is_ending = self._is_paused = self._has_more = False
        self._state, self._all, self._left = WAITING, 0, {WHOLE: 0, PARTS: 0}
        self._videos: set[str] = set()
        self._thread: threading.Thread | None = None

    def status(self) -> dict[str, int | str]:
        """``whole``: so many can be found. ``parts``: so many were also looked at closely."""
        if self._has_lost_them():
            self.look_again()
        return {"state": PAUSED if self._is_paused and self._state != READY else self._state, "all": self._all,
                "whole": self._all - self._left[WHOLE], "parts": self._all - self._left[PARTS]}

    def has_seen_all(self) -> bool:
        """Each photo that has a small picture was looked at as a whole."""
        return self._has_seen_all

    def _has_lost_them(self) -> bool:
        """The file was deleted or damaged after the work was done."""
        if self._state != READY or self._all == self._left[WHOLE]:
            return False
        try:
            return self._traces.is_empty()
        except (sqlite3.Error, OSError):  # Windows does not throw away a damaged file while another thread has it open
            return True

    def pause(self, is_paused: bool) -> None:
        self._is_paused = is_paused
        self._wake.set()

    def look_again(self) -> None:
        """When the user wants to search, and when there may be new small pictures."""
        self._has_more = True
        with self._lock:
            if not self._is_ending and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._run, name="traces", daemon=True)
                self._thread.start()
        self._wake.set()

    def end(self) -> None:
        """Ends after the pictures it is at."""
        self._is_ending = True
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    # --- In the background -----------------------------------------------------------------

    def _run(self) -> None:
        while not self._is_ending:
            self._has_more = False
            try:
                self._state = self._round()
            except DiskFull:
                self._state = FULL
            except NewerLibrary:
                self._state = READY
            except Exception as error:  # noqa: BLE001 - the page must still be served
                logger.exception("The photos are not looked at now: {}", error)
                self._state = WAITING
            if not self._has_more:
                self._model.let_go()
            self._wake.clear()
            if not self._has_more and not self._is_ending:
                self._wake.wait(None if self._state == READY else _LOOK_AGAIN_S)

    def _round(self) -> str:
        """Everything that is missing now."""
        if not self._library.is_there:
            return READY
        self._wait_for_my_turn()
        wanted = list(dict.fromkeys(sha256 for _, sha256 in self._library.pictures_wanted()))
        self._traces.forget_others(set(wanted))
        there, looks = self._pictures.sizes(), self._traces.looks()
        pictures = [sha256 for sha256 in wanted if sha256 in there]
        left = {look: [one for one in pictures if looks.get(one, 0) < look] for look in (WHOLE, PARTS)}
        self._videos = {one.sha256 for one in self._library.facts_of_all() if one.is_video}
        to_come = self._sort_out_videos(left, pictures)
        self._all, self._left = len(pictures), {WHOLE: len(left[WHOLE]), PARTS: len(left[PARTS]) + to_come}
        if not self._bad.issuperset(left[WHOLE]):
            self._has_seen_all = False
        self._bad.intersection_update(left[WHOLE])  # not emptied: this round can end before it comes to them
        for look, some in left.items():
            if look == PARTS and not self._has_seen_all:
                self._has_seen_all = True
                self._tell()
            while some:
                self._wait_for_my_turn(look)
                if self._is_ending or self._has_more:  # new photos come before the parts of the old ones
                    return WAITING
                self._state = WORKING
                self._model.be_ready()  # when it cannot be, that is not the fault of a picture
                traces, untouched = self._look_at(some[:_TOGETHER], look)
                # One that cannot be looked at is not waited for. The next round tries it again.
                bad = {*some[:_TOGETHER]}.difference(untouched, [one.sha256 for one in traces])
                some = untouched + some[_TOGETHER:]
                if look == WHOLE:
                    self._bad |= bad
                    self._all, self._left = self._all - len(bad), {which: count - len(bad) for which, count in self._left.items()}
                if traces:
                    self._traces.keep(traces)
                self._left[look] -= len(traces)
        return READY

    def _sort_out_videos(self, left: dict[int, list[str]], pictures: list[str]) -> int:
        """A video is looked at closely when it has moments, and again when there are more of them now. Without any, its first
        picture was all there is. How many have not been read for moments yet."""
        moments, seen = self._pictures.how_many_moments(), self._traces.how_many_vectors(self._videos)
        not_close = set(left[PARTS])

        def is_due(one: str) -> bool:
            if one not in self._videos:
                return one in not_close
            return bool(moments.get(one)) and (one in not_close or seen.get(one) != moments[one])
        left[PARTS] = list(filter(is_due, pictures))
        return len((not_close & self._videos) - moments.keys())

    def _look_at(self, pictures: Sequence[str], look: int) -> tuple[list[Trace], list[str]]:
        """The traces, and the pictures whose turn did not come because something else went first."""
        waiting, found = list(pictures)[::-1], []

        def work() -> None:
            stand_back()
            while not self._is_ending and not self._must_wait(look):
                try:
                    sha256 = waiting.pop()
                except IndexError:  # another one took the last
                    return
                try:
                    found.append(self._look_at_one(sha256, look))
                except Exception as error:  # noqa: BLE001 - one picture must not hold up the others
                    logger.warning("A small picture cannot be looked at: {}", error)

        threads = [threading.Thread(target=work, name="trace", daemon=True) for _ in range(AT_ONCE)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return found, waiting[::-1]

    def _look_at_one(self, sha256: str, look: int) -> Trace:
        if look == PARTS and sha256 in self._videos:
            return self._look_at_moments(sha256)
        image = _opened(self._pictures.get(sha256) or b"")
        if look == WHOLE:
            return Trace(sha256, WHOLE, colour_shares(image), self._model.pictures([image]))
        known = self._traces.whole_of(sha256)
        colours, whole = known or (colour_shares(image), self._model.pictures([image])[0])
        # One after the other: together they are no faster, and need more memory.
        return Trace(sha256, PARTS, colours, np.stack([whole, *(self._model.pictures([part])[0] for part in parts_of(image))]))

    def _look_at_moments(self, sha256: str) -> Trace:
        """They take the place of its first picture, which often shows little. Without any, that one stays."""
        images = list(map(_opened, self._pictures.moments(sha256) or [self._pictures.get(sha256) or b""]))
        return Trace(sha256, PARTS, np.mean(list(map(colour_shares, images)), axis=0),
                     np.stack([self._model.pictures([image])[0] for image in images]))

    def _must_wait(self, look: int = WHOLE) -> bool:
        return self._is_paused or self._is_busy() or not self._files.has(PICTURES) or (look == PARTS and self._others_first())

    def _wait_for_my_turn(self, look: int = WHOLE) -> None:
        while not self._is_ending and self._must_wait(look) and not (look == PARTS and self._has_more):
            self._state = WAITING
            self._model.let_go()
            self._wake.clear()
            if not self._is_ending:
                self._wake.wait(_STAND_BACK_S)


def _opened(jpeg: bytes) -> Image.Image:
    with Image.open(io.BytesIO(jpeg)) as file:
        return file.convert("RGB")


def parts_of(image: Image.Image) -> list[Image.Image]:
    width, height = image.size
    return [
        image.crop((round(x * width), round(y * height),
                    max(1, round((x + _PART_SIDE) * width)), max(1, round((y + _PART_SIDE) * height))))
        for x, y in _PARTS
    ]


def colour_shares(image: Image.Image) -> np.ndarray:
    """How much of the picture has each of :data:`COLOURS`, as shares that add up to one."""
    hsv = np.asarray(image.convert("RGB").resize((64, 64), Image.Resampling.BOX).convert("HSV"), np.float32)
    hue, strength, light = hsv[..., 0] * 360 / 255, hsv[..., 1] / 255, hsv[..., 2] / 255
    names = np.select(
        [light < 0.2, (strength < 0.15) & (light > 0.8), strength < 0.15,
         ((hue < 45) | (hue >= 345)) & (light < 0.65) & (hue >= 12) & (hue < 345),
         ((hue >= 330) | (hue < 12)) & (strength < 0.5) & (light > 0.6),
         (hue < 12) | (hue >= 345), hue < 45, hue < 70, hue < 160, hue < 195, hue < 255, hue < 290],
        [9, 11, 10, 8, 7, 0, 1, 2, 3, 4, 5, 6], 7)
    return np.bincount(names.ravel(), minlength=len(COLOURS)) / names.size
