"""Finds the pairs of pictures whose hashes are worth a closer look."""
from __future__ import annotations

from typing import Callable, Iterator

import numpy as np

# Bits of 64. Two hashes at most _NEAR apart agree. From there to _FAR a pHash still says
# something: one shot in a brighter light, or a person who walked on.
_NEAR = 10
_FAR = 16


def _near_dup_neighbors(int_hashes: list[int], threshold: int):
    """Return ``neighbors(i) -> list[int]``: the indices ``j > i`` whose pHash
    is within ``threshold`` Hamming of record ``i``, ascending (#526)."""
    known = np.array(int_hashes, dtype=np.uint64)

    def neighbors(i: int) -> list[int]:
        apart = np.bitwise_count(known[i + 1:] ^ known[i])
        return (np.flatnonzero(apart <= threshold) + i + 1).tolist()

    return neighbors


def far_pairs(
    phashes: list[int],
    dhashes: list[int],
    dark: list[bool],
    threshold: int,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> Iterator[tuple[int, int, bool]]:
    """``(i, j, one is dark)`` of the pairs that the near-duplicate search does not look
    at, although one of the hashes says that the pictures may show one scene.

    ``dark`` marks a picture with too little contrast for its hashes to be trusted; that
    search leaves it out. Two others were looked at when their pHash is within
    ``threshold``. A threshold below _NEAR, the default, asks for fewer look-alikes, so it
    gets none here. ``progress`` hears how many of the pictures are searched."""
    if threshold < _NEAR:
        return
    near_phash, near_dhash = _near_dup_neighbors(phashes, _FAR), _near_dup_neighbors(dhashes, _NEAR)
    for i in range(len(phashes)):
        progress(i, len(phashes))
        close = near_dhash(i)
        agree = set(close)
        for j in sorted(agree.union(near_phash(i))):
            apart = (phashes[i] ^ phashes[j]).bit_count()
            one_dark = dark[i] or dark[j]
            if (apart <= _NEAR or j in agree) if one_dark else apart > threshold:
                yield i, j, one_dark
