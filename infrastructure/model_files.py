"""Fetches the files of the search model once, when the user wants to search.

They are 1.2 GB, so they do not come with the app. This is the only thing that the search asks the network for: nothing of
the library is sent. Each file is fixed to one version and checked against its SHA-256 before it gets its name, so a file
that has its name is whole. What was fetched before a stop is kept, and the next start goes on from there.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path
import shutil
import threading
from typing import NamedTuple

import httpx
from loguru import logger

from infrastructure.app_data import app_data_root

MISSING, FETCHING, READY = "missing", "fetching", "ready"
# Why it ended: no network; the disk is full; the folder cannot be written; what came is not the file.
OFFLINE, NO_ROOM, NO_PLACE, BROKEN = "offline", "no_room", "no_place", "broken"

# SigLIP 2, base, 224 px, made by Google, Apache 2.0, in the ONNX form of onnx-community on Hugging Face.
REVISION = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"
_SOURCE = f"https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/{REVISION}/"


class ModelFile(NamedTuple):
    name: str
    source: str
    size: int
    sha256: str


PICTURES = ModelFile("vision_model_q4.onnx", _SOURCE + "onnx/vision_model_q4.onnx", 63_267_466,
                     "03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa")
WORDS = ModelFile("tokenizer.json", _SOURCE + "tokenizer.json", 34_363_039,
                  "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322")
SENTENCES = ModelFile("text_model.onnx", _SOURCE + "onnx/text_model.onnx", 1_129_469_657,
                      "baf12d941beabafafb14f7b4adb38dc15be18681b964a84410ec53d9d65e6293")
# The first is enough to begin with the photos.
FILES = (PICTURES, WORDS, SENTENCES)

# PP-OCRv5 in its small form, made by PaddlePaddle, Apache 2.0, in the ONNX form of its makers. It reads the letters in the
# photos. The search works without it.
_LETTERS = "https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_"
_LETTERS_REC = _LETTERS + "rec_onnx/resolve/ed152b8b495f84de93cda5709d768548a9127622/"
LETTERS_FIND = ModelFile("letters_find.onnx", _LETTERS + "det_onnx/resolve/e6f4fa85f00e168c862bc462aebca69eef9b3d3d/inference.onnx",
                         4_826_518, "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d")
LETTERS_READ = ModelFile("letters_read.onnx", _LETTERS_REC + "inference.onnx", 16_534_782,
                         "da72dc72ca4dc220df0dfde68c1dedc31c58d3e76a25871122e5056227d50092")
LETTERS_SIGNS = ModelFile("letters.yml", _LETTERS_REC + "inference.yml", 148_345,
                          "5dfeb2777f6d0db8177d8128a8acfcf6e6276dc4ac73ea3bf0dc06d6a5e85d8e")
LETTERS = (LETTERS_FIND, LETTERS_READ, LETTERS_SIGNS)

_BLOCK = 1 << 20
_TIMEOUT_S = 30.0
# After so many seconds it is tried again. Whatever arrives in between starts this list anew.
_TRY_AGAIN_S = (1.0, 3.0, 10.0, 30.0)
# Other programs, and Windows itself, need room on this disk too.
_ROOM_LEFT = 3 * 1024**3


class _Broken(Exception):
    """What came is not the file that was asked for."""


class _NoRoom(Exception):
    """It does not fit on the disk."""


@contextmanager
def _answer(source: str, start: int, size: int) -> Iterator[tuple[Iterator[bytes], bool]]:
    """The file from ``start`` on, and whether it does begin there. ``size`` is that of the whole file."""
    headers = {"User-Agent": "photo-manager", "Accept-Encoding": "identity"}
    if start:
        headers["Range"] = f"bytes={start}-"
    with httpx.stream("GET", source, headers=headers, timeout=_TIMEOUT_S, follow_redirects=True) as answer:
        answer.raise_for_status()
        goes_on = answer.status_code == httpx.codes.PARTIAL_CONTENT
        # A network that wants a login first answers with a page of its own, and says that all is well.
        if answer.headers.get("Content-Length") != str(size - start if goes_on else size):
            raise httpx.RemoteProtocolError("another file was sent")
        yield answer.iter_raw(), goes_on


class ModelFiles:
    def __init__(
        self, folder: Path | None = None, files: Sequence[ModelFile] = FILES, tell: Callable[[], None] = lambda: None,
    ) -> None:
        """``tell`` is called when all are here."""
        self._tell = tell
        self.folder = folder or app_data_root() / "search-model"
        self._files = files
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._failed: str | None = None

    def path(self, file: ModelFile) -> Path:
        return self.folder / file.name

    def has(self, file: ModelFile) -> bool:
        return _size(self.path(file)) == file.size

    @property
    def is_ready(self) -> bool:
        return all(map(self.has, self._files))

    def status(self) -> dict[str, int | str]:
        everything = sum(file.size for file in self._files)
        if self.is_ready:
            return {"state": READY, "done": everything, "all": everything}
        is_running = self._thread is not None and self._thread.is_alive()
        return {"state": FETCHING if is_running else self._failed or MISSING, "done": self._done(), "all": everything}

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive() and not self._stop.is_set():
                return
            before, self._stop, self._failed = self._thread, threading.Event(), None
            self._thread = threading.Thread(target=self._run, args=(self._stop, before), name="search-model", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """What is here stays, and the next start goes on from there."""
        self._stop.set()

    def _part(self, file: ModelFile) -> Path:
        return self.folder / f"{file.name}.part"

    def _done(self) -> int:
        return sum(file.size if self.has(file) else min(_size(self._part(file)), file.size) for file in self._files)

    def _run(self, stop: threading.Event, before: threading.Thread | None) -> None:
        if before is not None:  # it was told to stop, and may still write
            before.join()
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            for file in self._files:
                if not self.has(file) and not self._fetch(file, stop):
                    return
            self._tell()
        except _Broken as error:
            logger.warning("The search model is not as expected: {}", error)
            self._failed = BROKEN
        except _NoRoom:
            self._failed = NO_ROOM
        except OSError as error:
            logger.warning("The search model cannot be kept: {}", error)
            self._failed = NO_ROOM if error.errno == errno.ENOSPC else NO_PLACE
        except Exception as error:  # noqa: BLE001 - besides its own, httpx raises several others for a proxy it cannot use
            logger.warning("The search model could not be fetched: {!r}", error)
            self._failed = OFFLINE

    def _fetch(self, file: ModelFile, stop: threading.Event) -> bool:
        """False when it was stopped."""
        tries = 0
        while True:
            before = _size(self._part(file))
            try:
                return self._go_on(file, stop)
            except httpx.HTTPError as error:
                tries = 0 if _size(self._part(file)) > before else tries
                if tries == len(_TRY_AGAIN_S):
                    raise
                logger.debug("The search model stops coming, and is asked for again: {}", error)
                if stop.wait(_TRY_AGAIN_S[tries]):
                    return False
                tries += 1

    def _go_on(self, file: ModelFile, stop: threading.Event) -> bool:
        part = self._part(file)
        start = _size(part)
        if start > file.size:
            part.unlink()
            start = 0
        if shutil.disk_usage(self.folder).free < file.size - start + _ROOM_LEFT:
            raise _NoRoom
        found = hashlib.sha256()
        if start:
            with part.open("rb") as known:
                while block := known.read(_BLOCK):
                    found.update(block)
        if start < file.size:
            with _answer(file.source, start, file.size) as (blocks, goes_on), part.open("ab" if goes_on else "wb") as out:
                if not goes_on:
                    start, found = 0, hashlib.sha256()
                for block in blocks:
                    if stop.is_set():
                        return False
                    start += len(block)
                    if start > file.size:
                        break
                    out.write(block)
                    found.update(block)
                out.flush()
                os.fsync(out.fileno())  # or a power cut could leave a file of this size with nothing in it
            if start < file.size:
                raise httpx.RemoteProtocolError("it ended too early")
        if start > file.size or found.hexdigest() != file.sha256:
            part.unlink()
            raise _Broken(file.name)
        part.replace(self.path(file))
        return True


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0
