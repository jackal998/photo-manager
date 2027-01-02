"""Reads the letters in a picture: signs, documents, names on clothes.

PP-OCRv5 in its small form, made by PaddlePaddle, Apache 2.0: one model finds the lines, the other reads them, in
Traditional and Simplified Chinese, English and Japanese. It runs on this computer, as the search model does.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
import threading
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial import ConvexHull, QhullError

from infrastructure.image_service import NoLongerWanted
from infrastructure.model_files import LETTERS_FIND, LETTERS_READ, LETTERS_SIGNS, ModelFiles
from infrastructure.quiet_onnxruntime import onnxruntime

# The longest side of a picture that is read. In the small pictures of 512 px a third of the letters is found.
LONG_SIDE = 960
# From the settings that come with the model.
_INK, _LINE, _GROW, _HEIGHT = 0.3, 0.6, 1.5, 48
_WIDEST = 1600  # the widest line that is read at once, in pixels at that height
_SURE = 0.7
# Lines read at once. More are slower: they no longer fit in the fast memory of the processor.
_TOGETHER = 2


class LetterModel:
    def __init__(self, files: ModelFiles) -> None:
        self._files = files
        self._lock = threading.Lock()
        self._loaded: tuple[Any, Any, list[str]] | None = None

    def be_ready(self) -> tuple[Any, Any, list[str]]:
        """Loads the model, and raises when it cannot be loaded."""
        with self._lock:
            if self._loaded is None:
                # The first answer of the model is "nothing", the last one a space.
                signs = ["", *_signs(self._files.path(LETTERS_SIGNS)), " "]
                self._loaded = _session(self._files.path(LETTERS_FIND)), _session(self._files.path(LETTERS_READ)), signs
            return self._loaded

    def let_go(self) -> None:
        """Gives back the memory, when there is nothing left to read."""
        with self._lock:
            self._loaded = None

    def read(self, image: Image.Image, is_wanted: Callable[[], bool] = lambda: True) -> list[str]:
        """The lines in a picture of which the model is sure. Raises :class:`NoLongerWanted`: a page of text takes seconds."""
        find, read, signs = self.be_ready()
        image = image.convert("RGB")
        lines = [_cut(image, corners) for corners in _lines(find, image)]
        # Lines of like length together, so little is computed for empty space.
        lines.sort(key=lambda line: line.shape[1])
        found: list[str] = []
        for at in range(0, len(lines), _TOGETHER):
            if not is_wanted():
                raise NoLongerWanted
            found += [text for text, sure in _say(read, signs, lines[at:at + _TOGETHER]) if text.strip() and sure >= _SURE]
        return list(dict.fromkeys(found))


def _session(path: Path) -> Any:
    runtime = onnxruntime()
    options = runtime.SessionOptions()
    options.log_severity_level = 3
    options.intra_op_num_threads = 1  # several pictures at once are faster than one after another
    # Every line has another length, and the memory for each would be kept: 600 MB in place of 1 GB for three pictures at
    # once, and no slower.
    options.enable_cpu_mem_arena = False
    return runtime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def _lines(find: Any, image: Image.Image) -> Iterator[np.ndarray]:
    """The four corners of each line."""
    scale = min(1.0, LONG_SIDE / max(image.size))
    width, height = (max(32, round(side * scale / 32) * 32) for side in image.size)
    pixels = np.asarray(image.resize((width, height), Image.Resampling.BILINEAR), np.float32)[..., ::-1] / 255
    pixels = (pixels - (0.485, 0.456, 0.406)) / (0.229, 0.224, 0.225)
    ink = find.run(None, {"x": pixels.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    spots, _ = ndimage.label(ink > _INK, np.ones((3, 3)))
    for number, where in enumerate(ndimage.find_objects(spots), 1):
        ys, xs = np.nonzero(spots[where] == number)
        if len(xs) < 10 or ink[where][ys, xs].mean() < _LINE:
            continue
        corners = _box(np.stack([xs + where[1].start, ys + where[0].start], axis=1).astype(float))
        if corners is not None:
            yield corners * (image.width / width, image.height / height)


def _say(read: Any, signs: list[str], lines: list[np.ndarray]) -> list[tuple[str, float]]:
    """What is written in each line, and how sure the model is of it."""
    batch = np.zeros((len(lines), 3, _HEIGHT, max(line.shape[1] for line in lines)), np.float32)
    for row, line in zip(batch, lines, strict=True):
        row[:, :, : line.shape[1]] = line.transpose(2, 0, 1)
    said = []
    for chances in read.run(None, {"x": batch})[0]:
        best = chances.argmax(axis=1)
        new = (best != 0) & (best != np.concatenate([[0], best[:-1]]))
        said.append(("".join(signs[sign] for sign in best[new]), float(chances.max(axis=1)[new].mean()) if new.any() else 0.0))
    return said


def _box(points: np.ndarray) -> np.ndarray | None:
    """The smallest rectangle around the points at any angle, a little wider: the model marks the core of a line."""
    try:
        hull = points[ConvexHull(points).vertices]
    except QhullError:
        return None
    edges = np.roll(hull, -1, axis=0) - hull
    best = None
    for along in edges / np.linalg.norm(edges, axis=1, keepdims=True):
        turned = hull @ np.array([along, (-along[1], along[0])]).T
        low, high = turned.min(axis=0), turned.max(axis=0)
        if best is None or np.prod(high - low) < best[0]:
            best = np.prod(high - low), along, low, high
    assert best is not None
    _, along, low, high = best
    wide, tall = high - low
    if min(wide, tall) < 3:
        return None
    grow = _GROW * wide * tall / (2 * (wide + tall))
    low, high = low - grow, high + grow
    corners = np.array([(low[0], low[1]), (high[0], low[1]), (high[0], high[1]), (low[0], high[1])])
    corners = corners @ np.array([along, (-along[1], along[0])])
    # Begin at the top left and go round as a clock does.
    return np.roll(corners, -int(corners.sum(axis=1).argmin()), axis=0)


def _cut(image: Image.Image, corners: np.ndarray) -> np.ndarray:
    top, side = np.linalg.norm(corners[1] - corners[0]), np.linalg.norm(corners[3] - corners[0])
    if side >= 1.5 * top:  # a line from top to bottom is read lying on its side
        corners, top, side = np.roll(corners, -1, axis=0), side, top
    width = int(np.clip(round(_HEIGHT * top / side), 16, _WIDEST))
    a, b, c, d = corners
    line = image.transform((width, _HEIGHT), Image.Transform.QUAD, (*a, *d, *c, *b), Image.Resampling.BILINEAR)
    return np.asarray(line, np.float32)[..., ::-1] / 127.5 - 1


def _signs(path: Path) -> list[str]:
    """The list of signs from the settings, one "- x" a line. PyYAML takes half a second for it."""
    lines = path.read_text(encoding="utf-8").split("\n")
    signs = []
    for line in lines[lines.index("  character_dict:") + 1:]:
        if not line.startswith("  - "):
            break
        sign = line[4:]
        if len(sign) > 1 and sign[0] == sign[-1] == "'":
            sign = sign[1:-1].replace("''", "'")
        elif len(sign) > 1 and sign[0] == sign[-1] == '"':
            sign = sign[1:-1].encode().decode("unicode_escape")
        signs.append(sign)
    return signs
