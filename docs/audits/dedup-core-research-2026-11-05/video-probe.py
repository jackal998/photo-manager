"""Research, not part of the app: are two videos the same recording?

    python video-probe.py A B

Reads two pictures 0.4 s apart at five places of each video and compares what looks
the same and what moved. Needs PyAV (``pip install av``), which the app does not have.
Prints numbers only. The findings are in ``progress/2026-12-25-video-compare.md``.
"""
import struct
import sys

import av
import numpy as np

PLACES = (0.1, 0.3, 0.5, 0.7, 0.9)
GAP_S = 0.4


def _boxes(data):
    at = 0
    while at + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, at)
        if size < 8 or at + size > len(data):
            return
        yield kind, data[at + 8 : at + size]
        at += size


def _index(path):
    """The index (``moov``) of an MP4 or MOV file, or nothing."""
    with open(path, "rb") as file:
        while len(head := file.read(8)) == 8:
            size, kind = struct.unpack(">I4s", head)
            skip = size - 8
            if size == 1:
                skip = struct.unpack(">Q", file.read(8))[0] - 16
            if kind == b"moov":
                return file.read(skip)
            if size == 0 or skip < 0:
                break
            file.seek(skip, 1)
    return b""


def crop_note(path):
    """The part a player shows, as (left, top, right, bottom) shares of the picture.

    Phones write it (``clap``) into Live Photo clips. A converter may obey it or not, and
    PyAV does not tell. ``None`` when there is no such note, or one that makes no sense.
    """
    for kind, track in _boxes(_index(path)):
        if kind != b"trak":
            continue
        for name in (b"mdia", b"minf", b"stbl", b"stsd"):
            track = next((body for kind, body in _boxes(track) if kind == name), b"")
        entry = next((body for _, body in _boxes(track[8:])), b"")  # after version and count
        note = next((body for kind, body in _boxes(entry[78:]) if kind == b"clap"), b"")
        if len(note) < 32:
            continue
        width, height = struct.unpack_from(">HH", entry, 24)
        wn, wd, hn, hd, xn, xd, yn, yd = struct.unpack(">8i", note[:32])
        if not (width and height and wd > 0 and hd > 0 and xd > 0 and yd > 0):
            return None
        wide, high = wn / wd / width, hn / hd / height
        left, top = (1 - wide) / 2 + xn / xd / width, (1 - high) / 2 + yn / yd / height
        found = (left, top, left + wide, top + high)
        if wide <= 0 or high <= 0 or min(found) < -0.01 or max(found) > 1.01 or found == (0, 0, 1, 1):
            return None
        return found
    return None


def _small(frame, part):
    """The picture, or a part of it, as 64 x 64 grey levels the way a player turns it."""
    if part:
        grey = frame.reformat(format="gray").to_ndarray()
        (h, w), (left, top, right, bottom) = grey.shape, part
        grey = grey[max(0, round(top * h)) : round(bottom * h), max(0, round(left * w)) : round(right * w)]
        turned, frame = frame.rotation, av.VideoFrame.from_ndarray(np.ascontiguousarray(grey), format="gray")
    else:
        turned = frame.rotation
    grey = frame.reformat(width=128, height=128, format="gray", interpolation="AREA")
    grey = grey.to_ndarray().astype("f4").reshape(64, 2, 64, 2).mean((1, 3))
    return np.rot90(grey, turned // 90)


def probe(path):
    """The length in seconds and the picture pairs, as (view, place, 2, 64, 64) grey levels.

    The views are the whole picture and, when the file has a crop note, the part it names.
    """
    pairs = []
    part = crop_note(path)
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
                pair.append([_small(frame, view) for view in ((None, part) if part else (None,))])
                if len(pair) == 2:
                    pairs.append(pair)
                    break
    # From (place, picture, view) to (view, place, picture).
    return length, np.moveaxis(np.array(pairs), 2, 0) if pairs else np.empty((1, 0, 2, 64, 64))


def alike(a, b):
    a, b = a - a.mean(), b - b.mean()
    size = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum()) / size if size > 1e-6 else 0.0


def compare(one, two):
    """Lengths apart, the least alike place, and how alike the movement is.

    Of the views the two that look most alike count, and only their movement is judged.
    """
    (length1, a), (length2, b) = one, two
    if a.shape[1] != len(PLACES) or b.shape[1] != len(PLACES):
        return None
    look, a, b = max(
        ((min(alike(x, y) for x, y in zip(v[:, 0], w[:, 0], strict=True)), v, w) for v in a for w in b),
        key=lambda found: found[0],
    )
    moves = [alike(x[1] - x[0], y[1] - y[0]) for x, y in zip(a, b, strict=True)]
    return abs(length1 - length2), look, float(np.median(moves))


if __name__ == "__main__":
    found = compare(probe(sys.argv[1]), probe(sys.argv[2]))
    if found is None:
        sys.exit("could not read all places")
    apart, look, move = found
    same = apart <= 0.25 and look >= 0.8 and move >= 0.5
    print(f"length apart {apart:.2f} s, look {look:.2f}, move {move:.2f}: {'same' if same else 'not shown to be the same'}")
