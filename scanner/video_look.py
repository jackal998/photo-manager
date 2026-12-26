"""Are two videos the same recording?

A converted or smaller copy of a video has other bytes, and looks alone do not settle it:
two takes from one tripod look the same. What moved does. So a video is known by two
pictures ``GAP_S`` apart at each of ``PLACES``: at every place the first pictures must be
alike, and so must the change from the first to the second.

A recording in which nothing moves is never called the same as another. A cut copy is not
the same recording either, because its places are others. The limits were measured on
made-up videos and then held unchanged on real ones
(``docs/audits/dedup-core-research-2026-11-05/progress/2026-12-25-video-compare.md``).
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from scanner.thumb_store import Thumb

# How the pictures are taken. Change it when any of this, or the reader, changes.
VIDEO_LOOK_RECIPE = "1"
PLACES = (0.1, 0.3, 0.5, 0.7, 0.9)
GAP_S = 0.4
SIDE = 64

# Same recording: lengths at most this far apart, ...
LENGTH_APART_S = 0.25
# ... the least alike place at least this alike, ...
LOOK_MIN = 0.8
# ... and the change at the middle one of the places, in order, at least this alike.
MOVE_MIN = 0.5

# Videos in memory at a time (twice, some 160 KB each). Fewer have to be read from the disk
# more often, which takes most of the time.
_BLOCK = 512
_HEAD = struct.Struct("<dB")
_VIEW = (len(PLACES), 2, SIDE, SIDE)


@dataclass(frozen=True)
class VideoLook:
    """What a video looks like. ``views`` is ``(view, place, picture, y, x)``, each value
    the sum of four grey levels so that nothing is rounded away: the whole
    picture and, for a clip with a crop note, the part a player shows. Converters obey the
    note or ignore it, so a copy can equal either."""

    length: float
    views: np.ndarray

    def to_bytes(self) -> bytes:
        return _HEAD.pack(self.length, len(self.views)) + zlib.compress(
            self.views.astype("<u2").tobytes(), 1
        )

    @staticmethod
    def from_bytes(data: bytes) -> VideoLook:
        """Raises ``ValueError`` when ``data`` is not what :meth:`to_bytes` makes."""
        try:
            length, count = _HEAD.unpack_from(data)
            views = np.frombuffer(zlib.decompress(data[_HEAD.size:]), "<u2").reshape(count, *_VIEW)
        except (struct.error, zlib.error) as error:
            raise ValueError("not a stored video look") from error
        return VideoLook(length, views)


@dataclass(frozen=True)
class StoredLook:
    """A look on the disk: a large library has too many for the memory."""

    length: float
    stored: Thumb


class _Block:
    """Some videos, ready to compare. A video with two views has two places in it."""

    def __init__(self, looks: Sequence[StoredLook], members: Sequence[int]) -> None:
        views = [VideoLook.from_bytes(looks[at].stored.bytes()).views for at in members]
        self.owner = np.repeat(members, [len(v) for v in views])
        self.length = np.array([looks[at].length for at in self.owner])
        pictures = np.concatenate(views).astype("f4")
        self.look = _level(pictures[:, :, 0])
        self.move = _level(pictures[:, :, 1] - pictures[:, :, 0])


def _level(pictures: np.ndarray) -> np.ndarray:
    """Each picture as a direction: brightness and contrast do not count, and the product
    of two is how alike they are (-1 to 1). A picture without any detail is like none."""
    flat = pictures.reshape(*pictures.shape[:2], -1)
    flat = flat - flat.mean(axis=2, keepdims=True)
    size = np.sqrt((flat * flat).sum(axis=2, keepdims=True))
    return np.divide(flat, size, out=np.zeros_like(flat), where=size > 1e-3)


def _alike(one: _Block, two: _Block) -> Iterator[tuple[int, int]]:
    look = np.min(
        [one.look[:, p] @ two.look[:, p].T for p in range(len(PLACES))], axis=0
    )
    near = np.abs(one.length[:, None] - two.length[None, :]) <= LENGTH_APART_S
    # Of the views of two videos, the two that look most alike decide.
    best: dict[tuple[int, int], tuple[float, int, int]] = {}
    for i, j in zip(*np.nonzero(near & (look >= LOOK_MIN)), strict=True):
        pair = int(one.owner[i]), int(two.owner[j])
        if pair[0] != pair[1] and (pair not in best or look[i, j] > best[pair][0]):
            best[pair] = look[i, j], i, j
    for pair, (_, i, j) in best.items():
        if np.median((one.move[i] * two.move[j]).sum(axis=1)) >= MOVE_MIN:
            yield min(pair), max(pair)


def same_recordings(
    looks: Sequence[StoredLook], cancelled: Callable[[], bool] = lambda: False
) -> list[tuple[int, int]]:
    """The pairs, as places in ``looks``, that show one recording. Every pair of nearly
    one length is compared. Stops early when ``cancelled``."""
    order = sorted(range(len(looks)), key=lambda at: looks[at].length)
    blocks = [order[at:at + _BLOCK] for at in range(0, len(order), _BLOCK)]
    found: set[tuple[int, int]] = set()
    for at, members in enumerate(blocks):
        if cancelled():
            break
        one = _Block(looks, members)
        found.update(_alike(one, one))
        for others in blocks[at + 1:]:
            if cancelled() or looks[others[0]].length - looks[members[-1]].length > LENGTH_APART_S:
                break
            found.update(_alike(one, _Block(looks, others)))
    return sorted(found)
