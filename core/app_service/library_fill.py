"""Hands what a scan learned to the library (infrastructure/library.py), and the small pictures it made
(infrastructure/made_pictures.py). Opens no photo or video."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable
from datetime import datetime, timedelta, timezone, UTC
import os
from pathlib import Path

from loguru import logger

from core.app_service.thumbnail_handover import picture_of_scan
from infrastructure.library import Library, NewerLibrary, SeenFile
from infrastructure.made_file import DiskFull
from infrastructure.made_pictures import Made, MadePictures
from scanner.dedup import HashResult
from scanner.facts import RECORDED, Fact
from scanner.hasher import HASH_RECIPE_VERSION
from scanner.media_extract import MediaExtract

_VIDEOS = frozenset({"mp4", "mov"})
# About a kilometre. A file whose notes name two places says nothing about its own.
_ONE_PLACE = 0.01
# So many small pictures are written together.
_TOGETHER = 200


class FillLibrary:
    """A ``KeepFacts`` of a scan over the folders ``sources``. Whatever goes wrong here, the scan goes on."""

    def __init__(self, sources: Iterable[Path]) -> None:
        self._sources = list(sources)
        self._library = Library()
        self._pictures = MadePictures()

    def __call__(self, results: list[HashResult], extracts: dict[Path, MediaExtract]) -> None:
        try:
            files = [
                seen_file(one, extracts.get(one.record.path)) for one in results if _can_be_text(one.record.path)
            ]
            seen = {one.path for one in files}
            others = [path for path in self._library.paths() if path not in seen]
            # Windows takes "trip" and "Trip" for one name, and the scan may have found the other one this time.
            spelled = {os.path.normcase(path): path for path in seen}
            here = {
                path: spelled.get(os.path.normcase(as_scanned), as_scanned)
                for path, as_scanned in under_sources(self._sources, others).items()
            }
            gone = set(gone_from(self._sources, here.values()))
            now_at = {path: as_scanned for path, as_scanned in here.items() if path != as_scanned and as_scanned in seen}
            self._library.keep(files, [path for path, as_scanned in here.items() if as_scanned in gone], now_at)
            self._library.copy()
            self._keep_pictures(results)
        except DiskFull:
            logger.warning("The disk is too full to keep the small pictures that this scan made")
        except NewerLibrary:
            logger.warning("A newer version of the app made the library; this scan is not in it")
        except Exception as error:  # noqa: BLE001 - a scan that took an hour must not fail for it
            logger.exception("The library did not take over this scan: {}", error)

    def _keep_pictures(self, results: list[HashResult]) -> None:
        """Those the scan had to make anyway. The others are made later (``library_pictures``)."""
        wanted = {sha256 for _, sha256 in self._library.pictures_wanted()} - self._pictures.sizes().keys()
        here = list({one.sha256: one for one in results if one.sha256 in wanted and one.thumb is not None}.values())
        for at in range(0, len(here), _TOGETHER):
            some = here[at:at + _TOGETHER]
            self._pictures.keep([Made(one.sha256, jpeg) for one in some if (jpeg := _small_picture(one)) is not None])


def _small_picture(result: HashResult) -> bytes | None:
    try:
        return picture_of_scan(result)
    except (OSError, IndexError, RuntimeError, ValueError):  # the file of the scan that holds them had a fault
        return None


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
        recipe=str(HASH_RECIPE_VERSION),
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


def take_out_deleted(library: Library, deleted: Iterable[str]) -> None:
    """Files that the app itself has just deleted: they are not shown until the next scan."""
    try:
        gone = [path for path in deleted if not os.path.lexists(path)]
        if gone and library.is_there:
            library.keep((), gone)
    except Exception as error:  # noqa: BLE001 - the files are deleted all the same; the next scan sees it too
        logger.warning("The library does not know yet which files were deleted: {}", error)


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
        # The place of a drive that is away leads nowhere, and the folder around it still names it.
        there = next((one for one in (folder, *folder.parents) if os.path.lexists(one)), None)
        return set() if there is not None and os.path.exists(there) else None
    except OSError:
        return None


def under_sources(sources: Iterable[Path], paths: Iterable[str]) -> dict[str, str]:
    """Those of ``paths`` that are in one of the folders ``sources``, and what each is called there. A folder can have
    two names: a drive letter and the name of the network drive, or a link. Otherwise one file would count as two."""
    sources = list(sources)
    real_sources = [(source, Path(os.path.realpath(source))) for source in sources]
    drives: dict[str, bool] = {}  # to ask a drive that is away takes seconds, each time
    folders: dict[Path, Path | None] = {}

    def folder_here(folder: Path) -> Path | None:
        if any(folder.is_relative_to(source) for source in sources):
            return folder
        if folder.anchor not in drives:
            drives[folder.anchor] = os.path.exists(folder.anchor)
        if not drives[folder.anchor]:
            return None
        real = Path(os.path.realpath(folder))
        return next((source / real.relative_to(known) for source, known in real_sources if real.is_relative_to(known)), None)

    found = {}
    for path in paths:
        folder = Path(path).parent
        if folder not in folders:
            folders[folder] = folder_here(folder)
        here = folders[folder]
        if here is not None:
            found[path] = path if here == folder else str(here / os.path.basename(path))
    return found


def _can_be_text(path: Path) -> bool:
    """A name can hold half a character; a database takes no such text."""
    try:
        str(path).encode()
    except UnicodeEncodeError:
        logger.warning("A file whose name holds half a character is not in the library")
        return False
    return True
