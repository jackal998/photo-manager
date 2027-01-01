"""Makes the small pictures of the library in the background, one after the other, the newest first.

It reads the originals and writes only into ``infrastructure/made_pictures.py``. It can be paused,
stands back while a scan runs, and goes on after a restart where it was, because what is there is not
made again. A picture that the page asks for before its turn is made at once.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import os
import sqlite3
import sys
import threading

from loguru import logger

from infrastructure.image_service import NoLongerWanted
from infrastructure.library import Library, NewerLibrary, SeenFile
from infrastructure.made_pictures import DiskFull, Made, MadePictures
from scanner.thumbnail import THUMBNAIL_SIDE

# ``(path, side, is it still wanted?) -> JPEG``, None when nobody here can read the file.
MakePicture = Callable[[str, int, Callable[[], bool]], "bytes | None"]

READY, WORKING, WAITING, PAUSED, AWAY, FULL = "ready", "working", "waiting", "paused", "away", "full"

# Two at a time leave the computer to its user.
_AT_ONCE = 2
_TOGETHER = 16
# So many photos in a row whose file is not there mean that the drive is away, not the photos.
_MISSING_IN_A_ROW = 20
_LOOK_AGAIN_S = 300.0
_STAND_BACK_S = 2.0


class _NotThere(Exception):
    """No file of this photo can be reached now."""


class _Changed(Exception):
    """The file is not the one that was scanned. The next scan takes it in."""


class PictureMaker:
    def __init__(
        self, library: Library, pictures: MadePictures, make: MakePicture, is_busy: Callable[[], bool] = lambda: False
    ) -> None:
        self._library, self._pictures, self._make, self._is_busy = library, pictures, make, is_busy
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._is_ending = self._is_paused = self._has_more = False
        self._state, self._done, self._all = WAITING, 0, 0
        self._thread: threading.Thread | None = None

    # --- For the page --------------------------------------------------------------------

    def status(self) -> dict[str, int | str]:
        return {"state": PAUSED if self._is_paused and self._state != READY else self._state,
                "done": self._done, "all": self._all}

    def picture_of(self, photo: int, is_wanted: Callable[[], bool] = lambda: True) -> bytes | None:
        """The small picture of a photo, made now when it is not there yet. Empty when there can be
        none, None when none of its files can be reached."""
        sha256, files = self._library.files_of(photo)
        if sha256 is None:
            return None
        known = self._pictures.get(sha256)
        if known is not None:
            return known
        try:
            jpeg = self._made_from(sha256, files, is_wanted)
        except _NotThere:
            return None
        except _Changed as now:
            return now.args[0] or b""
        try:
            self._pictures.keep([Made(sha256, jpeg)] if jpeg else [], [] if jpeg else [sha256])
        except (DiskFull, OSError, sqlite3.Error) as error:
            logger.debug("A small picture is not kept: {}", error)
        return jpeg or b""

    def pause(self, is_paused: bool) -> None:
        self._is_paused = is_paused
        self.look_again()

    def look_again(self) -> None:
        """After a scan, or when a drive may be back."""
        self._has_more = True
        if self._thread is None or not self._thread.is_alive():
            with self._lock:
                if self._is_ending or (self._thread is not None and self._thread.is_alive()):
                    return
                self._thread = threading.Thread(target=self._run, name="small-pictures", daemon=True)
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
                logger.exception("The small pictures are not made now: {}", error)
                self._state = READY
            self._wake.clear()
            if not self._has_more and not self._is_ending:
                self._wake.wait(None if self._state == READY else _LOOK_AGAIN_S)

    def _round(self) -> str:
        """Everything that is missing now."""
        if not self._library.is_there:
            return READY
        self._wait_for_my_turn()
        wanted = self._library.pictures_wanted()
        there, impossible = self._pictures.sizes(), self._pictures.without()
        left = [(photo, sha256) for photo, sha256 in wanted if sha256 not in there and sha256 not in impossible]
        self._all, self._done = len(wanted), len(wanted) - len(left)
        self._pictures.forget_others({sha256 for _, sha256 in wanted})
        missing = 0
        with ThreadPoolExecutor(_AT_ONCE, "small-picture", _stand_back) as pool:
            for at in range(0, len(left), _TOGETHER):
                jobs = left[at:at + _TOGETHER]
                self._wait_for_my_turn()
                if self._is_ending:
                    return WAITING
                self._state = WORKING
                made, without = [], []
                for (_, sha256), jpeg in zip(jobs, pool.map(self._attempt, jobs), strict=True):
                    if isinstance(jpeg, bytes):
                        made.append(Made(sha256, jpeg))
                    elif jpeg is None:
                        without.append(sha256)
                    missing = missing + 1 if jpeg is _NotThere else 0  # the last ones of this group
                self._pictures.keep(made, without)
                self._done += len(made) + len(without)
                if missing >= _MISSING_IN_A_ROW:
                    return AWAY
        return READY

    def _attempt(self, job: tuple[int, str]) -> bytes | None | type[Exception]:
        try:
            return self._made_from(job[1], self._library.files_of(job[0])[1], lambda: not self._is_ending)
        except (_NotThere, _Changed) as error:
            return type(error)
        except NoLongerWanted:
            return NoLongerWanted
        except Exception as error:  # noqa: BLE001 - a damaged photo can raise anything
            logger.debug("No small picture of photo {}: {}", job[0], error)
            return None

    def _made_from(self, sha256: str, files: list[SeenFile], is_wanted: Callable[[], bool]) -> bytes | None:
        """From any file of the photo that is there: they all show the same picture."""
        for file in sorted(files, key=lambda one: one.sha256 != sha256):
            try:
                found = os.stat(file.path)
            except OSError:
                continue
            jpeg = self._make(file.path, THUMBNAIL_SIDE, is_wanted)
            if (found.st_size, found.st_mtime_ns) != (file.size, file.mtime_ns):
                raise _Changed(jpeg)
            if jpeg is None and not os.path.exists(file.path):
                continue
            return jpeg
        raise _NotThere

    def _wait_for_my_turn(self) -> None:
        while not self._is_ending and (self._is_paused or self._is_busy()):
            self._state = WAITING
            self._wake.clear()
            if not self._is_ending:
                self._wake.wait(_STAND_BACK_S)


def _stand_back() -> None:
    """This thread gets the processor and the disk when nobody else wants them."""
    if sys.platform == "win32":  # pragma: no cover - the coverage gate runs on every system
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.SetThreadPriority(ctypes.c_void_p(kernel32.GetCurrentThread()), 0x00010000)  # THREAD_MODE_BACKGROUND_BEGIN
