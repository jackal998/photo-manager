"""Which photos are still to be read for letters, and what is written in one.

The originals are opened by ``core/app_service/library_pictures.py``, which knows when a file may be read. A video is read
from the moments that were made of it, so its original is not needed again.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
import io
import os

from loguru import logger
from PIL import Image

from infrastructure.image_service import NoLongerWanted
from infrastructure.letter_model import LetterModel
from infrastructure.letters import Letters, Written
from infrastructure.made_pictures import MadePictures

# Each reads one picture on one core and needs about 100 MB. One core stays free for the rest of the app.
AT_ONCE = min(8, max(1, (os.cpu_count() or 2) - 1))
# So many are kept at once, and lost at most when the computer stops.
TOGETHER = 64


class LetterReading:
    def __init__(self, pictures: MadePictures, letters: Letters, model: LetterModel, wants: Callable[[], bool]) -> None:
        """``wants``: whether letters are to be read now."""
        self._pictures, self._letters, self._model, self.wants = pictures, letters, model, wants

    def left(self, wanted: Sequence[tuple[int, str]], videos: Collection[int]) -> list[tuple[int, str]]:
        """Those to be read, in the same order. A video comes again when there are more moments of it."""
        there, moments = self._letters.how_many_pictures(), self._pictures.how_many_moments()
        return [(photo, sha256) for photo, sha256 in wanted
                if there.get(sha256, 0) != (moments.get(sha256, 0) if photo in videos else 1)]

    def be_ready(self) -> None:
        self._model.be_ready()

    def let_go(self) -> None:
        self._model.let_go()

    def of_video(self, sha256: str, may_go_on: Callable[[], bool]) -> Written | None:
        return self.of(sha256, self._pictures.moments(sha256), may_go_on)

    def of(self, sha256: str, jpegs: Sequence[bytes], may_go_on: Callable[[], bool]) -> Written | None:
        """Raises :class:`NoLongerWanted`. In an empty picture nothing is written. None when something else went wrong, such as
        too little memory: the next round tries it again."""
        lines: list[str] = []
        for jpeg in filter(None, jpegs):
            try:
                with Image.open(io.BytesIO(jpeg)) as image:
                    lines += self._model.read(image, may_go_on)
            except NoLongerWanted:
                raise
            except Exception as error:  # noqa: BLE001 - one picture must not hold up the others
                logger.warning("A picture cannot be read for letters now: {}", error)
                return None
        return Written(sha256, len(jpegs), "\n".join(dict.fromkeys(lines)))

    def keep(self, some: Iterable[Written]) -> None:
        self._letters.keep(some)

    def forget_others(self, wanted: Collection[str]) -> None:
        self._letters.forget_others(wanted)
