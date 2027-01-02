"""The model that puts sentences and pictures into one space: SigLIP 2, base, 224 px.

Made by Google, Apache 2.0. The files are the ONNX form of it from Hugging Face, fixed to one
revision and checked against the hashes below. Nothing is sent anywhere but the download itself.
"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import os
from pathlib import Path
import urllib.request

import numpy as np
from PIL import Image

from scripts.library_trial.table import without_table

_REVISION = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"
_SOURCE = f"https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/{_REVISION}/"
_FILES = {
    "onnx/vision_model_q4.onnx": "03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa",
    "onnx/text_model_quantized.onnx": "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400",
    "tokenizer.json": "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322",
}
# The full size of the half that reads sentences: 1.1 GB in place of 0.3. It reads Chinese better.
_FULL_TEXT = {"onnx/text_model.onnx": "baf12d941beabafafb14f7b4adb38dc15be18681b964a84410ec53d9d65e6293"}
# Names the traces. Both sizes of the text half fit to the same traces, so it does not change with them.
NAME = f"siglip2-base-patch16-224 q4/q8 {_REVISION[:12]}"
# What the vectors of all words have in common: a row for clues in English, one for all others. A screenshot fits any word a
# little better than a photo does, so without taking this off screenshots crowd out the photos. See build_any_word.py.
ANY_WORD = Path(__file__).with_name("any_word.npy")
SIDE = 224
WIDTH = 768
_WORDS = 64


def fetch(folder: Path, full: bool = False) -> None:
    """Download what is missing, with ``full`` also the large text half."""
    fetch_files(folder, {Path(name).name: (_SOURCE + name, expected)
                         for name, expected in (_FILES | (_FULL_TEXT if full else {})).items()})


def fetch_files(folder: Path, files: dict[str, tuple[str, str]]) -> None:
    """Names with where they come from and their hash. A file whose content is not the expected one is not kept."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, (source, expected) in files.items():
        target = folder / name
        if target.is_file() and _sha256(target) == expected:
            continue
        print(f"downloading {name}", flush=True)
        partial = target.with_suffix(".part")
        with urllib.request.urlopen(source, timeout=60) as answer, partial.open("wb") as out:
            while block := answer.read(1 << 20):
                out.write(block)
        if _sha256(partial) != expected:
            partial.unlink()
            raise RuntimeError(f"{name} is not the expected file and was removed")
        partial.replace(target)


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class Model:
    """Vectors of length one: the product of two of them says how well they fit."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._text = self._vision = self._words = self._table = None
        self._rows = ""
        # The next photos and the next round ask for the same sentences again.
        self.sentence = lru_cache(maxsize=2000)(self.sentence)
        self._any_word = np.load(ANY_WORD) if ANY_WORD.is_file() else np.zeros((2, WIDTH), np.float32)

    @staticmethod
    def _session(model: str | bytes, small: bool = False):
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # as published it reports the computer, not the photos, to Microsoft
        import onnxruntime  # pylint: disable=import-outside-toplevel

        options = onnxruntime.SessionOptions()
        if small:
            # No second, rearranged copy of the numbers: 190 MB less, and 15 ms more for a sentence.
            options.add_session_config_entry("session.disable_prepacking", "1")
        return onnxruntime.InferenceSession(model, options, providers=["CPUExecutionProvider"])

    def pictures(self, images: list[Image.Image]) -> np.ndarray:
        if self._vision is None:
            self._vision = self._session(str(self._folder / "vision_model_q4.onnx"))
        pixels = np.stack([
            np.asarray(image.convert("RGB").resize((SIDE, SIDE), Image.Resampling.BILINEAR), np.float32)
            for image in images
        ])
        pixels = (pixels / 127.5 - 1).transpose(0, 3, 1, 2)
        return _unit(self._vision.run(["pooler_output"], {"pixel_values": pixels})[0])

    def sentence(self, text: str) -> np.ndarray:
        """What the text says beyond what any text says. Its product with a picture is no number between -1 and 1."""
        return self.plain(text) - self._any_word[0 if text.isascii() else 1]

    def plain(self, text: str) -> np.ndarray:
        if self._text is None:
            from tokenizers import Tokenizer  # pylint: disable=import-outside-toplevel

            words = Tokenizer.from_file(str(self._folder / "tokenizer.json"))
            words.padding = words.truncation = None
            self._words = words.compile()
            full = (self._folder / "text_model.onnx").is_file()
            model, self._rows, self._table = without_table(
                self._folder / ("text_model.onnx" if full else "text_model_quantized.onnx"))
            self._text = self._session(model, small=True)
        # The model was trained on small letters, and on 64 places of which the rest is 0.
        ids = [i for i in self._words.encode(text.lower()).ids if i not in (0, 1, 2)][: _WORDS - 1] + [1]
        row = np.zeros((1, _WORDS), np.int64)
        row[0, : len(ids)] = ids
        # The model gets only the rows of its table that the sentence needs, and where they are among these.
        needed, places = np.unique(row, return_inverse=True)
        return _unit(self._text.run(["pooler_output"], {
            "input_ids": places.reshape(row.shape).astype(np.int64), self._rows: self._table[needed]})[0])[0]


def _unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
