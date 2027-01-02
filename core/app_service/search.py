"""The search by words: it is off until the user wants it, for its model is 1.2 GB.

Once it is on, the model is fetched (``infrastructure/model_files.py``) and every photo is looked at once
(``core/app_service/library_traces.py``). Both go on by themselves after a restart.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from typing import Any

from core.app_service.library_traces import TraceMaker
from infrastructure.library import Library
from infrastructure.made_pictures import MadePictures
from infrastructure.model_files import ModelFiles
from infrastructure.search_model import NAME, SearchModel
from infrastructure.traces import Traces


class Search:
    def __init__(
        self, library: Library, pictures: MadePictures, files: ModelFiles, is_busy: Callable[[], bool] = lambda: False,
    ) -> None:
        self.files = files
        self._maker = TraceMaker(library, pictures, Traces(NAME), self.files, SearchModel(self.files, threads=1), is_busy)
        self._is_paused = False
        if self.is_on:
            self.start()

    @property
    def is_on(self) -> bool:
        """The folder of the model is there from the moment the user wanted it. So without the app's data it is off again."""
        return self.files.folder.exists()

    def status(self) -> dict[str, Any]:
        return {"on": self.is_on, "paused": self._is_paused, "model": self.files.status(), "photos": self._maker.status()}

    def start(self) -> None:
        """The user wants it. Also to try again what failed."""
        with suppress(OSError):  # the files say then that they cannot be kept
            self.files.folder.mkdir(parents=True, exist_ok=True)
        self.files.start()
        self.pause(False)
        self.look_again()

    def pause(self, is_paused: bool) -> None:
        """Until the user goes on, or the app starts again."""
        self._is_paused = is_paused
        self._maker.pause(is_paused)
        if is_paused:
            self.files.stop()
        elif self.is_on and not self.files.is_ready:
            self.files.start()

    def look_again(self) -> None:
        """There may be new photos."""
        if self.is_on:
            self._maker.look_again()

    def end(self) -> None:
        self.files.stop()
        self._maker.end()
