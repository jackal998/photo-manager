"""Finds the pairs of pictures whose hashes are worth a closer look."""
from __future__ import annotations

from typing import Callable, Iterator

import numpy as np

# Bits of 64. Two hashes at most _NEAR apart agree. From there to _FAR a pHash still says
# something: one shot in a brighter light, or a person who walked on.
_NEAR = 10
_FAR = 16


def near_pairs(
    phashes: list[int], dhashes: list[int | None], threshold: int, dhash_threshold: int
) -> Iterator[tuple[int, list[tuple[int, int, bool | None]]]]:
    """For each picture ``i`` that has any: ``(j, bits between the pHashes, do the dHashes
    agree)`` of the pictures ``j > i`` with a pHash 1 to ``threshold`` bits away, in order.
    None where one of the two has no dHash."""
    known = np.array(phashes, dtype=np.uint64)
    other = np.array([value or 0 for value in dhashes], dtype=np.uint64)
    has_other = np.array([value is not None for value in dhashes], dtype=bool)
    for i in range(len(phashes)):
        apart = np.bitwise_count(known[i + 1:] ^ known[i])
        near = np.flatnonzero((apart > 0) & (apart <= threshold))
        if not len(near):
            continue
        after = near + i + 1
        agree = (np.bitwise_count(other[after] ^ other[i]) <= dhash_threshold).tolist()
        if not has_other[i]:
            agree = [None] * len(after)
        elif not has_other[after].all():
            agree = [vote if known else None for vote, known in zip(agree, has_other[after].tolist(), strict=True)]
        yield i, list(zip(after.tolist(), apart[near].tolist(), agree, strict=True))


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
