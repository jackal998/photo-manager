"""Reads the few pictures of a video that ``scanner.video_look`` compares.

ffmpeg does it: the packaged app has one for playing videos. Every place is a run of its
own, which keeps a 4K video at some 350 MB, and a damaged file cannot take the app down.
"""

from __future__ import annotations

import functools
import json
import struct
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
from loguru import logger

from infrastructure.transcode_service import _CREATE_NO_WINDOW, _resolve_media_tool
from scanner.video_look import GAP_S, PLACES, SIDE, VideoLook

# A 4K video takes about a second for one place; the rest is for a slow network disk.
_LIMIT_S = 120
_CANCEL_POLL_S = 0.2
# ffmpeg may name the time of a picture a little before the asked one.
_EARLY_S = 0.017
# The last picture is not always there.
_BEFORE_END_S = 0.1
_THREADS = "2"
_WIDE = SIDE * 2  # two by two of these are summed
_INDEX_BYTES_MAX = 64 << 20

# Left, top, right, bottom, as shares of the picture.
Part = tuple[float, float, float, float]


class VideoReader:
    """``cancelled`` is asked while ffmpeg works, so a scan can stop at once."""

    def __init__(self, ffmpeg: str, ffprobe: str, cancelled: Callable[[], bool]) -> None:
        self._ffmpeg = ffmpeg
        self._ffprobe = ffprobe
        self._cancelled = cancelled

    @classmethod
    def find(cls, cancelled: Callable[[], bool]) -> VideoReader | None:
        """``None`` without ffmpeg next to the app or on PATH."""
        ffmpeg, ffprobe = _resolve_media_tool("ffmpeg"), _resolve_media_tool("ffprobe")
        return cls(ffmpeg, ffprobe, cancelled) if ffmpeg and ffprobe else None

    def read(self, path: Path) -> VideoLook | None:
        """``None`` when not all pictures could be read: damaged, very short, or no video."""
        about = self._about(path)
        if about is None:
            return None
        length, turned = about
        part = crop_note(path)
        if part is not None:
            part = _turn(part, turned)
        places = []
        for place in PLACES:
            pictures = self._pictures(path, length, place, part)
            if pictures is None:
                return None
            places.append(pictures)
        # From (place, view, picture) to (view, place, picture).
        return VideoLook(length, np.stack(places, axis=1))

    def _about(self, path: Path) -> tuple[float, int] | None:
        """The length in seconds, and by how much a player turns the picture."""
        out = self._run([
            self._ffprobe, "-v", "error", "-protocol_whitelist", "file", "-select_streams", "V:0",
            "-show_entries", "stream=duration:stream_side_data=rotation:format=duration",
            "-of", "json", str(path),
        ])
        try:
            about = json.loads(out or b"{}")
            video = about["streams"][0]
            length = float(video.get("duration") or about["format"]["duration"])
            notes = video.get("side_data_list", ())
            turned = next((int(n["rotation"]) for n in notes if "rotation" in n), 0)
        except (ValueError, KeyError, IndexError, TypeError):
            return None
        return (length, turned) if length > _BEFORE_END_S else None

    def _pictures(self, path: Path, length: float, place: float, part: Part | None) -> np.ndarray | None:
        """The two pictures at one place, as ``(view, picture, y, x)``."""
        first = length * place
        gap = min(GAP_S, length - _BEFORE_END_S - first)
        small = f"scale={_WIDE}:{_WIDE}:flags=area,format=gray"
        chain = f"[0:V:0]select='eq(n,0)+gte(t,{gap:.6f})'"
        views = 1
        if part is None:
            chain += f",{small}[out]"
        else:
            left, top, right, bottom = part
            views = 2
            chain += (
                f",split[whole][cut];[whole]{small}[a];[cut]crop=iw*{right - left:.6f}"
                f":ih*{bottom - top:.6f}:iw*{left:.6f}:ih*{top:.6f},{small}[b];[a][b]vstack[out]"
            )
        out = self._run([
            self._ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
            "-threads", _THREADS, *_whole_picture(self._ffmpeg),
            "-ss", f"{max(0.0, first - _EARLY_S):.6f}", "-i", str(path),
            "-filter_complex", chain, "-map", "[out]", "-frames:v", "2",
            "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1",
        ])
        if out is None or len(out) != 2 * views * _WIDE * _WIDE:
            return None
        grey = np.frombuffer(out, "u1").reshape(2, views, SIDE, 2, SIDE, 2)
        return grey.sum(axis=(3, 5), dtype="u2").swapaxes(0, 1)

    def _run(self, command: list[str]) -> bytes | None:
        """What the program prints; ``None`` when it failed, hung or the scan stopped."""
        try:
            process = subprocess.Popen(  # noqa: S603 - no shell, our own arguments
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW,
            )
        except OSError as error:
            logger.warning("could not start {}: {}", Path(command[0]).name, error)
            return None
        end = time.monotonic() + _LIMIT_S
        while True:
            try:
                out, _ = process.communicate(timeout=_CANCEL_POLL_S)
                return out if process.returncode == 0 else None
            except subprocess.TimeoutExpired:
                if self._cancelled() or time.monotonic() > end:
                    process.kill()
                    process.communicate()
                    return None


@functools.lru_cache(maxsize=4)
def _whole_picture(ffmpeg: str) -> tuple[str, ...]:
    """Since 7.1 ffmpeg obeys the crop note by itself and an older one does not. Both views
    are wanted, so it is told not to; an older one does not know the word."""
    try:
        words = subprocess.run(  # noqa: S603
            [ffmpeg, "-hide_banner", "-h", "long"], stdin=subprocess.DEVNULL, capture_output=True,
            timeout=30, check=False, creationflags=_CREATE_NO_WINDOW,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ()
    return ("-apply_cropping", "codec") if b"-apply_cropping" in words else ()


def _turn(part: Part, turned: int) -> Part:
    """``part`` in the picture as a player turns it; ``turned`` counts against the clock."""
    for _ in range(turned // 90 % 4):
        left, top, right, bottom = part
        part = top, 1 - right, bottom, 1 - left
    return part


def crop_note(path: Path) -> Part | None:
    """The part of the picture that a player shows, when an MP4 or MOV has such a note
    (``clap``). Phones write it into Live Photo clips and some others."""
    try:
        return _noted(_index(path))
    except (OSError, struct.error, ValueError):  # ValueError: a box longer than any file
        return None


def _index(path: Path) -> bytes:
    """The index (``moov``), without reading the pictures and sound before it."""
    with path.open("rb") as file:
        while len(head := file.read(8)) == 8:
            size, kind = struct.unpack(">I4s", head)
            rest = size - 8
            if size == 1:
                rest = struct.unpack(">Q", file.read(8))[0] - 16
            if kind == b"moov":
                return file.read(min(rest, _INDEX_BYTES_MAX)) if rest > 0 else b""
            if rest < 0:
                break
            file.seek(rest, 1)
    return b""


def _boxes(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    at = 0
    while at + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, at)
        if size < 8 or at + size > len(data):
            return
        yield kind, data[at + 8:at + size]
        at += size


def _noted(index: bytes) -> Part | None:
    for kind, box in _boxes(index):
        if kind != b"trak":
            continue
        for name in (b"mdia", b"minf", b"stbl", b"stsd"):
            box = dict(_boxes(box)).get(name, b"")
        entry = next((body for _, body in _boxes(box[8:])), b"")  # after version and count
        note = dict(_boxes(entry[78:])).get(b"clap", b"")
        if len(note) < 32:
            continue  # the sound, or a video without the note
        width, height = struct.unpack_from(">HH", entry, 24)
        numbers = struct.unpack_from(">8i", note)
        if not (width and height and min(numbers[1::2]) > 0):
            return None
        wide, high, right, down = (n / d for n, d in zip(numbers[::2], numbers[1::2], strict=True))
        # The note gives the size, and how far its middle is from the middle of the picture.
        left, top = (width - wide) / 2 + right, (height - high) / 2 + down
        part = left / width, top / height, (left + wide) / width, (top + high) / height
        fits = wide > 0 and high > 0 and min(part) >= 0 and max(part) <= 1
        return part if fits and part != (0, 0, 1, 1) else None
    return None
