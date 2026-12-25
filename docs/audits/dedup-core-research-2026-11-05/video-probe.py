"""Research, not part of the app: are two videos the same recording?

    python video-probe.py A B

Reads two pictures 0.4 s apart at five places of each video and compares what looks
the same and what moved. Needs PyAV (``pip install av``), which the app does not have.
Prints numbers only. The findings are in ``progress/2026-12-25-video-compare.md``.
"""
import sys

import av
import numpy as np

PLACES = (0.1, 0.3, 0.5, 0.7, 0.9)
GAP_S = 0.4


def probe(path):
    """The length in seconds and the picture pairs, as (place, 2, 64, 64) grey levels."""
    pairs = []
    with av.open(path) as movie:
        video = movie.streams.video[0]
        length = float(video.duration * video.time_base) if video.duration else movie.duration / 1e6
        start = float((video.start_time or 0) * video.time_base)
        for place in PLACES:
            wanted = (length * place, min(length * place + GAP_S, length - 0.1))
            pair = []
            movie.seek(int((start + wanted[0]) / video.time_base), stream=video, backward=True)
            for frame in movie.decode(video):
                if float(frame.pts * video.time_base) - start + 0.017 < wanted[len(pair)]:
                    continue
                grey = frame.reformat(width=128, height=128, format="gray", interpolation="AREA")
                grey = grey.to_ndarray().astype("f4").reshape(64, 2, 64, 2).mean((1, 3))
                pair.append(np.rot90(grey, frame.rotation // 90))
                if len(pair) == 2:
                    pairs.append(pair)
                    break
    return length, np.array(pairs)


def alike(a, b):
    a, b = a - a.mean(), b - b.mean()
    size = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum()) / size if size > 1e-6 else 0.0


def compare(one, two):
    """Lengths apart, the least alike place, and how alike the movement is."""
    (length1, a), (length2, b) = one, two
    if len(a) != len(PLACES) or len(b) != len(PLACES):
        return None
    look = min(alike(x, y) for x, y in zip(a[:, 0], b[:, 0], strict=True))
    moves = [alike(x[1] - x[0], y[1] - y[0]) for x, y in zip(a, b, strict=True)]
    return abs(length1 - length2), look, float(np.median(moves))


if __name__ == "__main__":
    found = compare(probe(sys.argv[1]), probe(sys.argv[2]))
    if found is None:
        sys.exit("could not read all places")
    apart, look, move = found
    same = apart <= 0.25 and look >= 0.8 and move >= 0.5
    print(f"length apart {apart:.2f} s, look {look:.2f}, move {move:.2f}: {'same' if same else 'not shown to be the same'}")
