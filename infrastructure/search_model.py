"""Puts pictures and sentences into one space, so that a sentence finds the pictures it fits.

The model is SigLIP 2 (``infrastructure/model_files.py``). It runs on the processor of this computer, and nothing leaves it.
Each half is loaded when it is needed first, and the one for pictures can be let go.
"""
from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
import threading
from typing import Any

import numpy as np
from PIL import Image

from infrastructure.model_files import PICTURES, REVISION, SENTENCES, WORDS, ModelFiles
from infrastructure.onnx_numbers import Model, numbers_in_file
from infrastructure.quiet_onnxruntime import onnxruntime

# Names the traces: those of another model cannot be compared with these.
NAME = f"siglip2-base-patch16-224 q4 {REVISION[:12]}"
WIDTH = 768
_SIDE = 224
# The model was trained on so many pieces of words, of which the rest is 0.
_PIECES = 64
_END = 1
_NO_WORDS = (0, 1, 2)
# What the vectors of all words have in common: a row for English, one for all others. A screenshot fits any word a little
# better than a photo does, so without taking this off screenshots crowd out the photos. Made on the trial branch from
# common words of many languages (scripts/library_trial/build_any_word.py), not from photos.
_ANY_WORD = Path(__file__).with_name("any_word.npy")


class SearchModel:
    """Vectors of length one: the product of two of them says how well they fit."""

    def __init__(self, files: ModelFiles, threads: int = 0) -> None:
        """``threads`` for pictures, 0 for all that the computer has."""
        self._files, self._threads = files, threads
        self._lock = threading.Lock()
        self._pictures: Any = None
        self._sentences: tuple[Any, Any, Model] | None = None
        self._any_word = np.load(_ANY_WORD)
        # The next round of a search asks for the same sentences again.
        self._plain = lru_cache(maxsize=2000)(self._read)

    def be_ready(self) -> Any:
        """Loads the half for pictures, and raises when it cannot be loaded."""
        with self._lock:
            if self._pictures is None:
                self._pictures = _session(str(self._files.path(PICTURES)), self._threads)
            return self._pictures

    def pictures(self, images: Sequence[Image.Image]) -> np.ndarray:
        session = self.be_ready()
        pixels = np.stack([
            np.asarray(image.convert("RGB").resize((_SIDE, _SIDE), Image.Resampling.BILINEAR), np.float32) for image in images])
        return _unit(session.run(["pooler_output"], {"pixel_values": (pixels / 127.5 - 1).transpose(0, 3, 1, 2)})[0])

    def sentence(self, text: str) -> np.ndarray:
        """What the text says beyond what any text says. So its product with a picture is no number between -1 and 1."""
        return self._plain(text) - self._any_word[0 if text.isascii() else 1]

    def be_ready_for_sentences(self) -> None:
        """Reads one: only then the numbers come from the disk, which can take seconds."""
        self._read("")

    def let_go(self) -> None:
        """Gives back the memory of the half for pictures, when there is none left to read."""
        with self._lock:
            self._pictures = None

    def let_go_of_sentences(self) -> None:
        """Gives back the memory of the other half, and its file: as long as a file is in use, Windows cannot delete it."""
        with self._lock:
            self._sentences = None

    def _read(self, text: str) -> np.ndarray:
        with self._lock:
            if self._sentences is None:
                self._sentences = self._load_sentences()
            words, session, model = self._sentences
        pieces = [one for one in words.encode(text.lower()).ids if one not in _NO_WORDS][: _PIECES - 1] + [_END]
        row = np.zeros((1, _PIECES), np.int64)
        row[0, : len(pieces)] = pieces
        # The model gets only the rows of its table that the sentence needs, and where they are among these.
        needed, places = np.unique(row, return_inverse=True)
        return _unit(session.run(["pooler_output"], {
            "input_ids": places.reshape(row.shape).astype(np.int64), model.rows: model.table[needed]})[0])[0]

    def _load_sentences(self) -> tuple[Any, Any, Model]:
        from tokenizers import Tokenizer  # pylint: disable=import-outside-toplevel  # 0.1 s and memory only who searches pays

        words = Tokenizer.from_file(str(self._files.path(WORDS)))
        words.padding = words.truncation = None
        model = numbers_in_file(self._files.path(SENTENCES))
        return words.compile(), _session(model.small, 0, model.folder), model


def _session(model: str | bytes, threads: int, folder: Path | None = None) -> Any:
    """``folder`` has the numbers of a model that is given without them."""
    runtime = onnxruntime()
    options = runtime.SessionOptions()
    options.intra_op_num_threads = threads
    if folder is not None:
        options.add_session_config_entry("session.model_external_initializers_file_folder_path", str(folder))
        # No rearranged copy of the numbers in memory: 330 MB less, and 40 ms more for a sentence.
        options.add_session_config_entry("session.disable_prepacking", "1")
    return runtime.InferenceSession(model, options, providers=["CPUExecutionProvider"])


def _unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
