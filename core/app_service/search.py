"""The search by words: it is off until the user wants it, for its model is 1.2 GB.

Once it is on, the model is fetched (``infrastructure/model_files.py``) and every photo is looked at once
(``core/app_service/library_traces.py``), then read for letters (``core/app_service/library_letters.py``). All go on by themselves after a restart.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
import sqlite3
from typing import Any

from loguru import logger

from core.app_service.library_letters import LetterReading
from core.app_service.library_traces import TraceMaker
from core.app_service.search_find import Asked, Finder
from infrastructure.letter_model import LetterModel
from infrastructure.letters import Letters
from infrastructure.library import Library, NewerLibrary
from infrastructure.made_pictures import MadePictures
from infrastructure.model_files import LETTERS, SENTENCES, WORDS, ModelFiles
from infrastructure.search_model import NAME, SearchModel
from infrastructure.traces import Traces


class NotReady(Exception):
    """The user has not switched the search on, or its model is still being fetched."""


class Search:
    def __init__(
        self, library: Library, pictures: MadePictures, files: ModelFiles, is_busy: Callable[[], bool] = lambda: False,
        ask_for_more: Callable[[], None] = lambda: None, others_first: Callable[[], bool] = lambda: False,
    ) -> None:
        """``ask_for_more`` is called when :attr:`wants_moments` or the wish for :attr:`letters` may have become true.
        ``others_first``: one of them is being made now."""
        self.files, self._ask_for_more = files, ask_for_more
        # By themselves: the search works without them, and must not seem to miss something while they come.
        self._letter_files = ModelFiles(files.folder, LETTERS, tell=ask_for_more)
        letters = Letters()
        self.letters = LetterReading(pictures, letters, LetterModel(self._letter_files), self._wants_letters)
        traces, model = Traces(NAME), SearchModel(self.files, threads=1)
        self._maker = TraceMaker(library, pictures, traces, self.files, model, is_busy, others_first, ask_for_more)
        self._finder = Finder(library, traces, letters, model)
        self._is_paused = False

    def resume(self) -> None:
        """The app starts: what was not finished goes on."""
        if self.is_on:
            self._go_on()

    @property
    def is_on(self) -> bool:
        """The folder of the model is there from the moment the user wanted it. So without the app's data it is off again."""
        return self.files.folder.exists()

    @property
    def wants_moments(self) -> bool:
        """Of the videos. They are made from the originals, and nobody else needs them."""
        return self.is_on and not self._is_paused

    def _wants_letters(self) -> bool:
        """Only when all photos can be found: the computer does one after the other."""
        return self.wants_moments and self._letter_files.is_ready and self._maker.has_seen_all()

    def status(self) -> dict[str, Any]:
        return {"on": self.is_on, "paused": self._is_paused, "model": self.files.status(), "photos": self._maker.status()}

    @property
    def can_find(self) -> bool:
        """What understands a sentence is here. Photos can be found as soon as they were looked at."""
        return self.files.has(WORDS) and self.files.has(SENTENCES)

    def prepare(self) -> None:
        """Somebody is about to search."""
        self._maker.status()  # it notices when what it made is gone
        if self.can_find:
            self._finder.prepare()

    def find(self, asked: Asked) -> dict[str, Any]:
        """Raises :class:`NotReady` while the model is not here, or what it saw is being made again."""
        if not self.can_find:
            raise NotReady
        self._maker.status()
        try:
            return self._finder.find(asked)
        except (sqlite3.DatabaseError, NewerLibrary) as error:
            logger.warning("No search now: {!r}", error)
            raise NotReady from error

    def start(self) -> None:
        """The user wants it. Also to try again what failed."""
        with suppress(OSError):  # the files say then that they cannot be kept
            self.files.folder.mkdir(parents=True, exist_ok=True)
        self._go_on()
        self._ask_for_more()

    def pause(self, is_paused: bool) -> None:
        """Until the user goes on, or the app starts again."""
        if is_paused:
            self._is_paused = True
            self._maker.pause(True)
            self.files.stop()
            self._letter_files.stop()
        elif self.is_on:
            self._go_on()
            self._ask_for_more()

    def _go_on(self) -> None:
        self._is_paused = False
        self._maker.pause(False)
        self.files.start()
        self._letter_files.start()
        self.look_again()

    def look_again(self) -> None:
        """There may be new photos."""
        if self.is_on:
            if not self._is_paused and not self._letter_files.is_ready:  # nobody is told when these did not come
                self._letter_files.start()
            self._maker.look_again()

    def end(self) -> None:
        self.files.stop()
        self._letter_files.stop()
        self._maker.end()
        self._finder.end()
