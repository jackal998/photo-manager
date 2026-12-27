"""Made-up photos of one scene: a wall with things in front of it. Between two shots held in
the hand all of it moves in the picture, and what is in front moves further."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter

SIZE = (1200, 900)


def _texture(dice: np.random.Generator, shape: tuple[int, int]) -> np.ndarray:
    coarse, fine = (gaussian_filter(dice.normal(size=(*shape, 3)), (s, s, 0)) for s in (40, 2))
    return 128 + 40 * coarse / coarse.std() + 14 * fine / fine.std()


def scene(seed: int = 1, hand: int = 0) -> Image.Image:
    """``hand``: by how many pixels the wall moved. The things in front moved twice as far."""
    dice = np.random.default_rng(seed)
    width, height = SIZE[0] + 40, SIZE[1] + 40
    picture = _texture(dice, (height, width))
    things = _texture(dice, (height, width))
    for column in range(4):
        left, top = 80 + column * 280, int(dice.integers(120, 420))
        x, y = left + hand, top + hand // 2
        picture[y : y + 330, x : x + 190] = things[top : top + 330, left : left + 190]
    whole = Image.fromarray(np.clip(picture, 12, 243).astype("u1"))
    return whole.crop((20 - hand, 20 - hand // 2, 20 - hand + SIZE[0], 20 - hand // 2 + SIZE[1]))


def save(image: Image.Image, path: Path, quality: int = 92) -> Path:
    image.save(path, "JPEG", quality=quality)
    return path
