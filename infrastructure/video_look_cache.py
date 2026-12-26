"""Keeps what the videos look like, so that the next scan does not read them again.

One file per video, named by its content: a moved or renamed video is found, a changed one
is not. ``infrastructure.housekeeping`` removes what no scan asked for in a while.
"""

from __future__ import annotations

import contextlib
import os
import uuid
from pathlib import Path

from loguru import logger

from infrastructure.app_data import app_data_root
from infrastructure.housekeeping import mark_used, trim_cache
from scanner.video_look import VIDEO_LOOK_RECIPE


class VideoLookCache:
    def __init__(self, folder: Path | None = None) -> None:
        self._root = folder or app_data_root() / "video_looks"
        self._folder = self._root / f"v{VIDEO_LOOK_RECIPE}"

    def get(self, sha256: str) -> bytes | None:
        path = self._path(sha256)
        try:
            data = path.read_bytes()
        except OSError:
            return None
        mark_used(path)
        return data

    def put(self, sha256: str, data: bytes) -> None:
        """Best effort: without it, the next scan reads the video again."""
        path = self._path(sha256)
        part = path.with_name(f"{path.stem}.{uuid.uuid4().hex}.tmp")
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            part.write_bytes(data)
            os.replace(part, path)
        except OSError as error:
            logger.warning("could not keep a video look: {}", error)
            with contextlib.suppress(OSError):  # Another program may hold it; it is trimmed later.
                part.unlink()

    def trim_disk_cache(self) -> int:
        """Remove old files; returns the bytes freed."""
        return trim_cache(self._root)

    def _path(self, sha256: str) -> Path:
        return self._folder / f"{sha256[:40].lower()}.look"
