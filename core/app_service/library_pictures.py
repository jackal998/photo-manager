"""Makes the small pictures of the library in the background, one after the other, the newest first.

It reads the originals and writes only into ``infrastructure/made_pictures.py``. It can be paused,
stands back while a scan runs or files are deleted, and goes on after a restart where it was, because what is there is not
made again. A picture that the page asks for before its turn is made at once, and the others wait meanwhile.

When all are made and the user wants to search by words, it opens each photo once more for what is written in it, for in a small
picture most letters cannot be read, and then takes some moments from the course of each video.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
from typing import Any, TypeVar

from loguru import logger

from core.app_service import library_letters
from core.app_service.library_letters import LetterReading
from infrastructure.image_service import NoLongerWanted
from infrastructure.letter_model import LONG_SIDE
from infrastructure.letters import Written
from infrastructure.library import Library, NewerLibrary, SeenFile
from infrastructure.made_file import DiskFull
from infrastructure.made_pictures import Made, MadePictures
from scanner.thumbnail import THUMBNAIL_SIDE

# ``(path, side, is it still wanted?) -> JPEG``, None when nobody here can read the file.
MakePicture = Callable[[str, int, Callable[[], bool]], "bytes | None"]
# The same for some moments of a video, empty when nobody here can read it. One that did not come is empty itself.
MakeMoments = Callable[[str, int, Callable[[], bool]], "list[bytes]"]

_T = TypeVar("_T")

READY, WORKING, WAITING, PAUSED, AWAY, FULL = "ready", "working", "waiting", "paused", "away", "full"

# Two at a time leave the computer to its user.
_AT_ONCE = 2
_TOGETHER = 16
# For what could not be read: after five minutes, and less and less often while nothing changes.
_LOOK_AGAIN_S = 300.0
_LOOK_AGAIN_AT_MOST_S = 3600.0
# A network drive that is switched off keeps a question waiting for half a minute.
_PATIENCE_S = 3.0
_ASK_AGAIN_S = 30.0
_STAND_BACK_S = 2.0
# The page asks for one picture after the other; only when it is quiet for so long it has what it wants.
_PAGE_IS_QUIET_S = 1.0
# One that hangs, on a drive that went away, must not hold up the photos on the others.
_PAGE_HANGS_S = 30.0
# A large photo on a slow drive takes about a second. One that hangs must not hold up a clearing for good.
_LET_GO_S = 10.0


class _NotThere(Exception):
    """No file of this photo can be reached now."""


class _NotNow(Exception):
    """Files are being deleted."""


class _Changed(Exception):
    """The file is not the one that was scanned. The next scan takes it in."""


class _Drives:
    """Which drives answer. Each is asked once for all its photos, and nobody waits long for it: a disk that
    wakes up slowly counts from the moment it answers."""

    def __init__(self, is_back: Callable[[], None]) -> None:
        """``is_back`` is called when one answers that had been given up."""
        self._is_back = is_back
        self._lock = threading.Lock()
        self._known: dict[str, tuple[bool, float]] = {}
        self._asked: dict[str, threading.Thread] = {}

    def answers(self, path: str) -> bool:
        drive = Path(path).anchor
        with self._lock:
            answer, until = self._known.get(drive, (False, 0.0))
            if time.monotonic() < until:
                return answer
            thread = self._asked.get(drive)
            if thread is None:
                thread = self._asked[drive] = threading.Thread(target=self._ask, args=(drive,), daemon=True)
                thread.start()
        thread.join(_PATIENCE_S)
        with self._lock:
            if self._asked.get(drive) is thread:  # no answer yet
                self._known[drive] = False, time.monotonic() + _ASK_AGAIN_S
            return self._known.get(drive, (False, 0.0))[0]

    def _ask(self, drive: str) -> None:
        answer = os.path.exists(drive)
        with self._lock:
            was_given_up = drive in self._known and not self._known[drive][0]
            self._known[drive] = answer, time.monotonic() + _ASK_AGAIN_S
            del self._asked[drive]
        if answer and was_given_up:
            self._is_back()

    def forget(self) -> None:
        with self._lock:
            self._known.clear()


class PictureMaker:
    def __init__(
        self, library: Library, pictures: MadePictures, make: MakePicture,
        is_busy: Callable[[], bool] = lambda: False, is_deleting: Callable[[], bool] = lambda: False,
        tell: Callable[[], None] = lambda: None,
        make_moments: MakeMoments = lambda *_: [], wants_moments: Callable[[], bool] = lambda: False,
    ) -> None:
        """``tell`` is called when there may be something new to look at."""
        self.letters: LetterReading | None = None
        self._make_moments, self._wants_moments = make_moments, wants_moments
        self._library, self._pictures, self._make = library, pictures, make
        self._is_busy, self._is_deleting, self._tell = is_busy, is_deleting, tell
        self._files = threading.Condition()
        self._in_hand = 0
        self._for_page, self._page_was_here = 0, float("-inf")
        self._drives = _Drives(self._go_on)
        self._away: set[str] = set()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._is_ending = self._is_paused = self._has_more = self._is_at_extras = False
        self._state, self._all = WAITING, 0
        self._missing: set[str] = set()  # by their content; the page makes some of them before their turn
        self._thread: threading.Thread | None = None

    # --- For the page --------------------------------------------------------------------

    def status(self) -> dict[str, int | str]:
        return {"state": PAUSED if self._is_paused and self._state != READY else self._state,
                "done": self._all - len(self._missing), "all": self._all}

    def is_behind(self) -> bool:
        """It is making small pictures that the page needs."""
        return self._state == WORKING and len(self._missing) > 0 and not self._is_at_extras

    def is_at_extras(self) -> bool:
        """It opens originals for more than their small pictures."""
        return self._is_at_extras and self._state == WORKING

    def picture_of(self, photo: int, is_wanted: Callable[[], bool] = lambda: True) -> bytes | None:
        """The small picture of a photo, made now when it is not there yet. Empty when there can be
        none, None when none of its files can be read now."""
        sha256, files = self._library.files_of(photo)
        if sha256 is None:
            return None
        known = self._pictures.get(sha256)
        if known is not None:
            return known
        try:
            with self._page_waits():
                jpeg = self._made_from(sha256, files, lambda path: self._make(path, THUMBNAIL_SIDE, lambda: is_wanted() and self._may_go_on()),
                                       is_for_page=True)
        except (_NotThere, _NotNow):
            return None
        except NoLongerWanted:
            if is_wanted():  # files are being deleted
                return None
            raise
        except _Changed as now:
            return now.args[0] or b""
        try:
            self._pictures.keep([Made(sha256, jpeg)] if jpeg else [], [] if jpeg else [sha256])
            self._missing.discard(sha256)
        except (DiskFull, OSError, sqlite3.Error) as error:
            logger.debug("A small picture is not kept: {}", error)
        return jpeg or b""

    def is_there(self, path: str) -> bool:
        """Whether the file can be reached, without a long wait for its drive."""
        return self._drives.answers(path) and os.path.exists(path)

    def pause(self, is_paused: bool) -> None:
        self._is_paused = is_paused
        self.look_again()

    def look_again(self) -> None:
        """After a scan, or when a drive may be back."""
        self._drives.forget()
        self._go_on()

    def drives_are_away(self, away: Collection[str]) -> None:
        """Somebody has looked. When one of them is back, or all are there, what is missing can be made."""
        was_away, self._away = self._away, set(away)
        if not away or was_away - self._away:
            self.look_again()

    def _go_on(self) -> None:
        self._has_more = True
        if self._thread is None or not self._thread.is_alive():
            with self._lock:
                if self._is_ending or (self._thread is not None and self._thread.is_alive()):
                    return
                self._thread = threading.Thread(target=self._run, name="small-pictures", daemon=True)
                self._thread.start()
        self._wake.set()

    def let_go(self) -> None:
        """To be called before files are deleted, when ``is_deleting`` is true already: Windows does not delete
        a file that is being read. None is taken up from then on, and this waits for those in hand."""
        with self._files:
            if not self._files.wait_for(lambda: self._in_hand == 0, _LET_GO_S):
                logger.warning("A photo is still being read for its small picture")

    def end(self) -> None:
        """Ends after the pictures it is at."""
        self._is_ending = True
        self._wake.set()
        with self._files:
            self._files.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    # --- In the background -----------------------------------------------------------------

    def _run(self) -> None:
        pause = _LOOK_AGAIN_S
        while not self._is_ending:
            pause = _LOOK_AGAIN_S if self._has_more else min(2 * pause, _LOOK_AGAIN_AT_MOST_S)
            self._has_more = False
            try:
                self._state = self._round()
            except DiskFull:
                self._state = FULL
            except NewerLibrary:
                self._state = READY
            except Exception as error:  # noqa: BLE001 - the page must still be served
                logger.exception("The small pictures are not made now: {}", error)
                self._state = WAITING
            self._tell()
            self._wake.clear()
            if not self._has_more and not self._is_ending:
                self._wake.wait(None if self._state == READY else pause)

    def _round(self) -> str:
        """Everything that is missing now."""
        if not self._library.is_there:
            return READY
        self._wait_for_my_turn()
        wanted = self._library.pictures_wanted()
        there, impossible = self._pictures.sizes(), self._pictures.without()
        left = [(photo, sha256) for photo, sha256 in wanted if sha256 not in there and sha256 not in impossible]
        self._all, self._missing = len(wanted), {sha256 for _, sha256 in left}
        self._pictures.forget_others({sha256 for _, sha256 in wanted})
        paths = self._library.paths_of_all()
        jobs = [job for job in left if any(map(self._drives.answers, paths.get(job[0], ())))]
        is_all_read = len(jobs) == len(left)
        while jobs:
            self._wait_for_my_turn()
            if self._is_ending:
                return WAITING
            self._state = WORKING
            some, jobs = jobs[:_TOGETHER], jobs[_TOGETHER:]
            results = self._attempt_all(some, self._attempt)
            jobs = [job for job, result in zip(some, results, strict=True) if result is _NotNow] + jobs
            made = [Made(sha256, jpeg) for (_, sha256), jpeg in zip(some, results, strict=True) if isinstance(jpeg, bytes)]
            without = [sha256 for (_, sha256), jpeg in zip(some, results, strict=True) if jpeg is None]
            if made or without:
                self._pictures.keep(made, without)
            self._missing.difference_update([one.sha256 for one in made], without)
            is_all_read = is_all_read and _NotThere not in results
        self._tell()
        self._is_at_extras = True
        try:
            # The letters of the photos do not wait for the videos, which can take hours. Then those of the new moments.
            for more in (self._letters_round, self._moments_round, self._letters_round):
                try:
                    is_all_read = more(paths) and is_all_read
                except (DiskFull, NewerLibrary):
                    raise
                except Exception as error:  # noqa: BLE001 - one of them must not keep the others from being made
                    logger.warning("Letters or moments cannot be had now: {!r}", error)
                    is_all_read = False
            return READY if is_all_read else AWAY
        finally:
            self._is_at_extras = False

    def _moments_round(self, paths: Mapping[int, Sequence[str]]) -> bool:
        """The moments of the videos that have none yet. Whether all of them could be read."""
        if not self._wants_moments():
            return True
        videos, there = {one.number for one in self._library.facts_of_all() if one.is_video}, self._pictures.with_moments()
        left = [job for job in self._library.pictures_wanted() if job[0] in videos and job[1] not in there]
        jobs = [job for job in left if any(map(self._drives.answers, paths.get(job[0], ())))]
        is_all_read = len(jobs) == len(left)
        while jobs and not self._has_more:  # the small pictures of new photos come first
            self._wait_for_my_turn()
            if self._is_ending or not self._wants_moments():
                break
            self._state = WORKING
            some, jobs = jobs[:_AT_ONCE], jobs[_AT_ONCE:]
            results = self._attempt_all(some, self._attempt_moments)
            jobs = [job for job, result in zip(some, results, strict=True) if result is _NotNow] + jobs
            for (_, sha256), jpegs in zip(some, results, strict=True):
                if isinstance(jpegs, list):
                    self._pictures.keep_moments(sha256, jpegs)
            is_all_read = is_all_read and _NotThere not in results
        return is_all_read

    def _letters_round(self, paths: Mapping[int, Sequence[str]]) -> bool:
        """What is written in the photos that were not read yet. Whether all of them could be read."""
        letters = self.letters
        if letters is None or not letters.wants():
            return True
        wanted = self._library.pictures_wanted()
        letters.forget_others({sha256 for _, sha256 in wanted})
        videos = {one.number for one in self._library.facts_of_all() if one.is_video}
        left = letters.left(wanted, videos)
        jobs = [job for job in left if job[0] in videos or any(map(self._drives.answers, paths.get(job[0], ())))]
        is_all_read = len(jobs) == len(left)

        def may_go_on() -> bool:  # the small pictures of new photos come first
            return self._may_go_on() and not self._has_more and not self._must_wait() and letters.wants()

        def attempt(job: tuple[int, str]) -> Written | type[Exception] | None:
            try:
                if job[0] in videos:
                    return letters.of_video(job[1], may_go_on)
                jpeg = self._attempt_original(job, LONG_SIDE)
                return jpeg if isinstance(jpeg, type) else letters.of(job[1], [jpeg or b""], may_go_on)
            except NoLongerWanted:
                return _NotNow
            except sqlite3.Error as error:
                logger.debug("The moments of a video cannot be read now: {}", error)
                return _NotThere

        try:
            while jobs and not self._has_more:
                self._wait_for_my_turn()
                if self._is_ending or not letters.wants():
                    break
                self._state = WORKING
                letters.be_ready()  # when it cannot be, that is not the fault of a photo
                some, jobs = jobs[:library_letters.TOGETHER], jobs[library_letters.TOGETHER:]
                results = self._attempt_all(some, attempt, library_letters.AT_ONCE, may_go_on)
                jobs = [job for job, result in zip(some, results, strict=True) if result is _NotNow] + jobs
                if found := [one for one in results if isinstance(one, Written)]:
                    letters.keep(found)
                is_all_read = is_all_read and _NotThere not in results
        finally:
            letters.let_go()
        return is_all_read

    def _attempt_moments(self, job: tuple[int, str]) -> list[bytes] | type[Exception]:
        def moments(path: str) -> list[bytes] | None:
            jpegs = self._make_moments(path, THUMBNAIL_SIDE, self._may_go_on)
            if not self._may_go_on():  # then it was broken off
                raise _NotNow
            return jpegs or None

        try:
            sha256, files = self._library.files_of(job[0])
            return self._made_from(sha256, files, moments) or [] if sha256 == job[1] else _Changed
        except (_Changed, _NotNow, _NotThere) as why:
            return type(why)
        except (sqlite3.Error, OSError, NewerLibrary) as error:
            logger.debug("No moments of video {} now: {}", job[0], error)
            return _NotThere
        except Exception as error:  # noqa: BLE001 - a damaged video can raise anything
            logger.debug("No moments of video {}: {}", job[0], error)
            return []

    def _may_go_on(self) -> bool:
        return not self._is_ending and not self._is_deleting()

    def _attempt_all(
        self, jobs: list[tuple[int, str]], attempt: Callable[[tuple[int, str]], Any], at_once: int = _AT_ONCE,
        may_go_on: Callable[[], bool] = lambda: True,
    ) -> list[Any]:
        """At the same time, on threads that do not keep the app open: a drive that went away can hold them for minutes."""
        results: list[Any] = [_NotNow] * len(jobs)
        waiting = list(enumerate(jobs))[::-1]

        def work() -> None:
            stand_back()
            while waiting:
                self._let_page_go_first()
                if self._is_ending or self._must_wait() or not may_go_on():
                    return
                try:
                    at, job = waiting.pop()
                except IndexError:  # the other one took the last
                    return
                results[at] = attempt(job)

        threads = [threading.Thread(target=work, name="small-picture", daemon=True) for _ in range(at_once)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results

    def _attempt(self, job: tuple[int, str]) -> bytes | None | type[Exception]:
        try:
            known = self._pictures.get(job[1])
        except (sqlite3.Error, OSError) as error:
            logger.debug("The small pictures cannot be read now: {}", error)
            return _NotThere
        # It is there when the page was faster.
        return self._attempt_original(job, THUMBNAIL_SIDE) if known is None else known or None

    def _attempt_original(self, job: tuple[int, str], side: int) -> bytes | None | type[Exception]:
        try:
            sha256, files = self._library.files_of(job[0])
        except (sqlite3.Error, OSError, NewerLibrary) as error:
            logger.debug("The library cannot be read now: {}", error)
            return _NotThere
        if sha256 != job[1]:  # a scan took in an edit since this round began; the next round makes it
            return _Changed
        try:
            return self._made_from(sha256, files, lambda path: self._make(path, side, self._may_go_on))
        except (_Changed, _NotNow) as why:
            return type(why)
        except NoLongerWanted:
            return _NotNow
        except (_NotThere, MemoryError):  # neither says anything about the photo
            return _NotThere
        except Exception as error:  # noqa: BLE001 - a damaged photo can raise anything
            logger.debug("No picture of photo {}: {}", job[0], error)
            return None

    def _made_from(
        self, sha256: str, files: list[SeenFile], make: Callable[[str], _T | None], *, is_for_page: bool = False
    ) -> _T | None:
        """From any file of the photo that is as it was scanned: they all show the same picture. When there is none, the
        page gets the picture of one that was changed, in :class:`_Changed`."""
        changed, is_later = None, False
        for file in sorted(files, key=lambda one: one.sha256 != sha256):
            if not self._drives.answers(file.path):
                is_later = True
                continue
            with self._one_in_hand():
                if is_as_scanned(file):
                    made = make(file.path)
                    # Asked again: it may have been exchanged or deleted while it was read.
                    if is_as_scanned(file):
                        if made is not None or _can_be_read(file.path):
                            return made
                        is_later = True
                        continue
                if os.path.exists(file.path):
                    changed = changed or file
        if changed is None or (is_later and not is_for_page):  # another copy may be read later
            raise _NotThere
        if not is_for_page:
            raise _Changed
        with self._one_in_hand():
            raise _Changed(make(changed.path))

    @contextmanager
    def _one_in_hand(self) -> Iterator[None]:
        with self._files:
            if self._is_deleting():
                raise _NotNow
            self._in_hand += 1
        try:
            yield
        finally:
            with self._files:
                self._in_hand -= 1
                self._files.notify_all()

    @contextmanager
    def _page_waits(self) -> Iterator[None]:
        with self._files:
            self._for_page += 1
            self._page_was_here = time.monotonic()
        try:
            yield
        finally:
            with self._files:
                self._for_page -= 1
                self._page_was_here = time.monotonic()
                self._files.notify_all()

    def _let_page_go_first(self) -> None:
        """Somebody looks at an empty place now; the rest has time."""
        with self._files:
            while not self._is_ending:
                left = self._page_was_here + (_PAGE_HANGS_S if self._for_page else _PAGE_IS_QUIET_S) - time.monotonic()
                if left <= 0:
                    return
                self._files.wait(left)

    def _must_wait(self) -> bool:
        return self._is_paused or self._is_busy() or self._is_deleting()

    def _wait_for_my_turn(self) -> None:
        while not self._is_ending and self._must_wait():
            self._state = WAITING
            self._wake.clear()
            if not self._is_ending:
                self._wake.wait(_STAND_BACK_S)


def is_as_scanned(file: SeenFile) -> bool:
    try:
        found = os.stat(file.path)
    except OSError:
        return False
    return (found.st_size, found.st_mtime_ns) == (file.size, file.mtime_ns)


def _can_be_read(path: str) -> bool:
    """Not while another program holds it, or its drive went away."""
    try:
        with open(path, "rb") as file:
            file.read(1)
    except OSError:
        return False
    return True


def stand_back() -> None:
    """This thread gets the processor and the disk when nobody else wants them."""
    if sys.platform == "win32":  # pragma: no cover - the coverage gate runs on every system
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.SetThreadPriority(ctypes.c_void_p(kernel32.GetCurrentThread()), 0x00010000)  # THREAD_MODE_BACKGROUND_BEGIN
