"""Hands what a scan learned to the library (infrastructure/library.py). Opens no photo or video."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable
from datetime import datetime, timedelta, timezone, UTC
import os
from pathlib import Path

from loguru import logger

from infrastructure.library import Library, NewerLibrary, SeenFile
from scanner.dedup import HashResult
from scanner.facts import RECORDED, Fact
from scanner.media_extract import MediaExtract

_VIDEOS = frozenset({"mp4", "mov"})
# About a kilometre. A file whose notes name two places says nothing about its own.
_ONE_PLACE = 0.01


class FillLibrary:
    """A ``KeepFacts`` of a scan over the folders ``sources``. Whatever goes wrong here, the scan goes on."""

    def __init__(self, sources: Iterable[Path], library: Library | None = None) -> None:
        self._sources = list(sources)
        self._library = library or Library()

    def __call__(self, results: list[HashResult], extracts: dict[Path, MediaExtract]) -> None:
        try:
            files = [
                seen_file(one, extracts.get(one.record.path)) for one in results if _can_be_text(one.record.path)
            ]
            self._library.keep(files)
            seen = {one.path for one in files}
            self._library.not_there(gone_from(self._sources, [p for p in self._library.paths_here() if p not in seen]))
            self._library.copy()
        except NewerLibrary:
            logger.warning("A newer version of the app made the library; this scan is not in it")
        except Exception as error:  # noqa: BLE001 - a scan that took an hour must not fail for it
            logger.exception("The library did not take over this scan: {}", error)


def seen_file(result: HashResult, extract: MediaExtract | None) -> SeenFile:
    record = result.record
    print_ = result.picture_digest
    facts = print_.facts if print_ is not None else frozenset()
    lat, lon = _place(facts)
    taken = _taken(result, extract, facts)
    return SeenFile(
        path=str(record.path), size=record.size or 0, mtime_ns=record.mtime_ns or 0, sha256=result.sha256,
        picture=print_.content.hex() if print_ is not None else None,
        kind="video" if record.file_type in _VIDEOS else "photo",
        taken=taken.isoformat(timespec="seconds") if taken else None,
        width=result.pixel_width, height=result.pixel_height, lat=lat, lon=lon, live=result.content_identifier,
    )


def _taken(result: HashResult, extract: MediaExtract | None, facts: Collection[Fact]) -> datetime | None:
    """In the time of the place, as on the clock of a camera. Most videos write UTC: a phone also
    says how far its clock was from it, and for the others it is the zone of this computer."""
    taken = result.exif_date
    if taken is None or extract is None or not (extract.exif_date_tag or "").startswith("QuickTime:"):
        return taken
    recorded = [value.split() for kind, value in facts if kind == RECORDED]
    try:
        if recorded:
            moment, zone = min(recorded)
            return datetime.fromtimestamp(int(moment), timezone(timedelta(seconds=int(zone)))).replace(tzinfo=None)
        return taken.replace(tzinfo=UTC).astimezone().replace(tzinfo=None)
    except (OSError, OverflowError, ValueError):  # Windows knows no zone for a date before 1970
        return taken


def _place(facts: Collection[Fact]) -> tuple[float | None, float | None]:
    lats, lons = (sorted(value for kind, value in facts if kind == axis) for axis in ("lat", "lon"))
    if not lats or not lons or lats[-1] - lats[0] > _ONE_PLACE or lons[-1] - lons[0] > _ONE_PLACE:
        return None, None
    return (lats[0], lons[0]) if abs(lats[0]) <= 90 and abs(lons[0]) <= 180 else (None, None)


def gone_from(sources: Iterable[Path], paths: Iterable[str]) -> list[str]:
    """Those of ``paths`` under ``sources`` that are not there any more. A folder is asked once. When its
    source does not answer, or is empty as the place of an unplugged disk is, nothing in it is gone."""
    gone: list[str] = []
    waiting = list(paths)
    for source in sources:
        folders: dict[Path, list[str]] = defaultdict(list)
        for path in waiting:
            if Path(path).is_relative_to(source):
                folders[Path(path).parent].append(path)
        missing = [
            path for folder, inside in folders.items() for names in [_names_in(folder)] if names is not None
            for path in inside if os.path.basename(path) not in names
        ]
        if missing and _names_in(source):
            gone += missing
            missing_here = set(missing)
            waiting = [path for path in waiting if path not in missing_here]
    return gone


def _names_in(folder: Path) -> set[str] | None:
    """Empty when the folder is not there; None when nobody can say."""
    try:
        return set(os.listdir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return set()
    except OSError:
        return None


def _can_be_text(path: Path) -> bool:
    """A name can hold half a character; a database takes no such text."""
    try:
        str(path).encode()
    except UnicodeEncodeError:
        logger.warning("A file whose name holds half a character is not in the library")
        return False
    return True
