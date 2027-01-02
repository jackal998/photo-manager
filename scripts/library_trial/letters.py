"""Reads the letters in a picture: signs, documents, names on clothes.

PP-OCRv5 in its small form, made by PaddlePaddle, Apache 2.0: one model finds the lines, the other
reads them, in Traditional and Simplified Chinese, English and Japanese. The files are the ONNX form that its makers
publish, fixed to one revision and checked against the hashes below.
"""
from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial import ConvexHull, QhullError

from scripts.library_trial.model import fetch_files

_HUB = "https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_"
_FILES = {
    "letters_find.onnx": (_HUB + "det_onnx/resolve/e6f4fa85f00e168c862bc462aebca69eef9b3d3d/inference.onnx",
                          "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d"),
    "letters_read.onnx": (_HUB + "rec_onnx/resolve/ed152b8b495f84de93cda5709d768548a9127622/inference.onnx",
                          "da72dc72ca4dc220df0dfde68c1dedc31c58d3e76a25871122e5056227d50092"),
    "letters.yml": (_HUB + "rec_onnx/resolve/ed152b8b495f84de93cda5709d768548a9127622/inference.yml", "5dfeb2777f6d0db8177d8128a8acfcf6e6276dc4ac73ea3bf0dc06d6a5e85d8e"),
}
# From the settings that come with the model.
LONG_SIDE = 960
_INK, _LINE, _GROW, _HEIGHT = 0.3, 0.6, 1.5, 48
# The widest line that is read at once, in pixels at that height.
_WIDEST = 1600
_SURE = 0.7
# Lines read at once. More are slower: they no longer fit in the fast memory of the processor.
_TOGETHER = 2


def fetch(folder: Path) -> None:
    fetch_files(folder, _FILES)


class Letters:
    def __init__(self, folder: Path) -> None:
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # as published it reports the computer, not the photos, to Microsoft
        import onnxruntime  # pylint: disable=import-outside-toplevel

        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        options.intra_op_num_threads = 1  # several pictures at once are faster than one after another
        self._find, self._read = (
            onnxruntime.InferenceSession(str(folder / name), options, providers=["CPUExecutionProvider"])
            for name in ("letters_find.onnx", "letters_read.onnx"))
        # The first answer of the model is "nothing", the last one a space.
        self._signs = ["", *_signs(folder / "letters.yml"), " "]

    def read(self, image: Image.Image, long_side: int = LONG_SIDE) -> list[tuple[str, float]]:
        """The lines in a picture, each with how sure the model is of it."""
        image = image.convert("RGB")
        lines = [_cut(image, corners) for corners in self._lines(image, long_side)]
        # Lines of like length together, so little is computed for empty space.
        lines.sort(key=lambda line: line.shape[1])
        found = []
        for at in range(0, len(lines), _TOGETHER):
            found += self._say(lines[at:at + _TOGETHER])
        return [(text, sure) for text, sure in found if text.strip() and sure >= _SURE]

    def _lines(self, image: Image.Image, long_side: int) -> Iterator[np.ndarray]:
        scale = min(1.0, long_side / max(image.size))
        width, height = (max(32, round(side * scale / 32) * 32) for side in image.size)
        pixels = np.asarray(image.resize((width, height), Image.Resampling.BILINEAR), np.float32)[..., ::-1] / 255
        pixels = (pixels - (0.485, 0.456, 0.406)) / (0.229, 0.224, 0.225)
        ink = self._find.run(None, {"x": pixels.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
        spots, _ = ndimage.label(ink > _INK, np.ones((3, 3)))
        for number, where in enumerate(ndimage.find_objects(spots), 1):
            ys, xs = np.nonzero(spots[where] == number)
            if len(xs) < 10 or ink[where][ys, xs].mean() < _LINE:
                continue
            corners = _box(np.stack([xs + where[1].start, ys + where[0].start], axis=1).astype(float))
            if corners is not None:
                yield corners * (image.width / width, image.height / height)

    def _say(self, lines: list[np.ndarray]) -> list[tuple[str, float]]:
        batch = np.zeros((len(lines), 3, _HEIGHT, max(line.shape[1] for line in lines)), np.float32)
        for row, line in zip(batch, lines):
            row[:, :, : line.shape[1]] = line.transpose(2, 0, 1)
        said = []
        for chances in self._read.run(None, {"x": batch})[0]:
            best = chances.argmax(axis=1)
            new = (best != 0) & (best != np.concatenate([[0], best[:-1]]))
            said.append(("".join(self._signs[sign] for sign in best[new]),
                         float(chances.max(axis=1)[new].mean()) if new.any() else 0.0))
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
    _, along, low, high = best
    wide, tall = high - low
    if min(wide, tall) < 3:
        return None
    grow = _GROW * wide * tall / (2 * (wide + tall))
    low, high = low - grow, high + grow
    corners = np.array([(low[0], low[1]), (high[0], low[1]), (high[0], high[1]), (low[0], high[1])])
    corners = corners @ np.array([along, (-along[1], along[0])])
    # Begin at the top left and go round as a clock does.
    start = int(corners.sum(axis=1).argmin())
    return np.roll(corners, -start, axis=0)


def _cut(image: Image.Image, corners: np.ndarray) -> np.ndarray:
    top, side = np.linalg.norm(corners[1] - corners[0]), np.linalg.norm(corners[3] - corners[0])
    if side >= 1.5 * top:  # a line from top to bottom is read lying on its side
        corners, top, side = np.roll(corners, -1, axis=0), side, top
    width = int(np.clip(round(_HEIGHT * top / side), 16, _WIDEST))
    a, b, c, d = corners
    line = image.transform((width, _HEIGHT), Image.Transform.QUAD, (*a, *d, *c, *b), Image.Resampling.BILINEAR)
    return np.asarray(line, np.float32)[..., ::-1] / 127.5 - 1


def _signs(path: Path) -> list[str]:
    """The list of signs from the settings, one "- x" a line. Not worth a reader of YAML."""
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
