"""Media type detection, filename parsing, and file-set constants.

Ported from sync_takeout.py with extensions for additional RAW formats.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MEDIA_EXTENSIONS = {
    ".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".webp",
    ".tif", ".tiff",
    ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2",
    ".mp4", ".mov", ".m4v", ".avi",
}

PHOTO_EXTENSIONS = MEDIA_EXTENSIONS - {".mp4", ".mov", ".m4v", ".avi"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".avi"}
RAW_EXTENSIONS = {".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2"}
LOSSY_EXTENSIONS = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".webp", ".tif", ".tiff"}

SKIP_FILENAMES = {"thumbs.db", "desktop.ini", "failed_inserting_exif.txt", ".ds_store"}

# Directory names that should NEVER be walked into during a scan. Match
# is case-insensitive against each path segment between scan root and
# file. Anything under one of these is system / OS-managed scratch
# space and treated as out-of-scope for dedup:
#
#   - ``$RECYCLE.BIN`` — Windows per-drive Recycle Bin. Files inside
#     are already user-deleted; including them in a scan also causes
#     send2trash to fail with WinError -2147024809 (E_INVALIDARG)
#     when the user tries to delete via the Execute Action flow,
#     because send2trash can't send a recycle-bin file to itself.
#   - ``System Volume Information`` — Windows shadow-copy / restore
#     point store. Hidden, system-owned, never user-meaningful media.
#   - ``.Trashes`` / ``.Trash-*`` — macOS / *nix trash dirs that show
#     up on networked drives mounted from non-Windows hosts. Same
#     "already deleted" semantics as ``$RECYCLE.BIN``.
#   - ``#recycle`` — Synology DSM's per-share Recycle Bin (#821). Lives
#     at the root of every share with the recycle bin enabled, so a
#     source pointed at a NAS share root walks straight into the user's
#     already-deleted files. Same "already deleted" semantics as
#     ``$RECYCLE.BIN``; named in #821 as the folder the walker was
#     believed to already skip.
#   - ``@eaDir`` — where a Synology NAS keeps the thumbnails it makes
#     itself, beside the photos. A share hides it, but a copy of the
#     folder made on the NAS brings it along. The NAS makes them again,
#     so they are nobody's photos and no copies to clear.
#
# This set is the single definition of the skip-prefix rule. Both the
# walker (new rows) and the manifest reconcile (#821, existing rows)
# read it through ``scanner.walker.has_skip_directory_ancestor`` — do
# not re-spell any of these names anywhere else.
SKIP_DIRECTORIES = {
    "$recycle.bin",
    "system volume information",
    ".trashes",
    ".trash",
    "#recycle",
    "@eadir",
}

# Google Takeout: "IMG_0107(1).HEIC" → base="IMG_0107", number=1
DUPE_RE = re.compile(r"^(.*)\((\d+)\)$")

# Edited-photo suffixes to strip when matching Live Photo pairs
EDITED_SUFFIXES = ["-已編輯", "(已編輯)", "-edited", "-Edit", "_edited", " edited"]


# ---------------------------------------------------------------------------
# File type detection
# ---------------------------------------------------------------------------

def _magic_type(path: Path) -> Optional[str]:
    """What the first 12 bytes of the file say. Raises ``OSError``.

    Stream-reads only the 12 header bytes — earlier versions used
    ``path.read_bytes()[:12]`` which pulled the entire file over the
    pipe before slicing. On NAS-stored HEIC libraries that doubled
    scan I/O because the subsequent ``compute_hashes`` pass reads
    the file again for the SHA / pHash single-pass (#446).
    """
    with open(path, "rb") as fh:
        return _type_told(fh.read(12))


def _type_told(header: bytes) -> Optional[str]:
    """The type that the first 12 bytes of a file tell; None when they tell none."""
    if header[:2] == b"\xff\xd8":
        return "jpeg"
    if header[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        brand = header[8:12].lower()
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis", b"hevc"):
            return "heic"
        if brand in (b"mp41", b"mp42", b"isom", b"iso2", b"avc1", b"f4v ", b"m4v "):
            return "mp4"
        if brand in (b"qt  ",):
            return "mov"
    return None


def is_video(path: str) -> bool:
    """True if the path's extension is a walked video format."""
    # For a list of 40,000 files: only a name that ends like a video is taken apart.
    return path[path.rfind(".") :].lower() in VIDEO_EXTENSIONS and os.path.splitext(path)[1] != ""


_TYPE_BY_NAME = {
    ".jpg": "jpeg", ".jpeg": "jpeg",
    ".heic": "heic", ".heif": "heic",
    ".dng": "raw", ".cr2": "raw", ".cr3": "raw",
    ".nef": "raw", ".arw": "raw", ".raf": "raw", ".rw2": "raw",
    ".tif": "raw", ".tiff": "raw",
    ".png": "png",
    ".gif": "gif",
    ".webp": "webp",
    ".mp4": "mp4", ".m4v": "mp4",
    ".mov": "mov",
    # #461 — .avi is in MEDIA_EXTENSIONS/VIDEO_EXTENSIONS (so it's walked
    # + counted), but was missing here, so get_file_type returned "skip"
    # and walker.py dropped it before FileRecord creation — silent data
    # loss. Map to "mp4" so it takes the video branch in compute_hashes
    # (stream SHA-256, phash=None), same as the other video formats.
    ".avi": "mp4",
}


def type_by_name(path: Path) -> str:
    """What the ending says: the types of :func:`get_file_type`, ``"skip"`` for no media file."""
    return _TYPE_BY_NAME.get(path.suffix.lower(), "skip")


def is_type_in_file(path: Path) -> bool:
    """Whether :func:`get_file_type` opens the file, as this ending is often wrong."""
    return type_by_name(path) in ("heic", "raw", "png", "gif", "webp")


def is_type_of(path: Path, header: bytes, file_type: str) -> bool:
    """Whether :func:`get_file_type` finds this type in a file that begins with ``header``."""
    told = _type_told(header[:12]) if is_type_in_file(path) else None
    return (told or type_by_name(path)) == file_type


def get_file_type(path: Path) -> tuple[str, bool]:
    """Return (file_type, needs_magic_check) for a media file.

    file_type is one of: 'jpeg' | 'heic' | 'raw' | 'png' | 'gif' | 'webp'
                         | 'mp4' | 'mov' | 'skip'
    needs_magic_check is True when the extension was ambiguous and magic bytes
    revealed a different type (caller should be aware the path might be misnamed).
    Raises ``OSError`` when the file cannot be opened.
    """
    declared = type_by_name(path)
    if is_type_in_file(path):
        actual = _magic_type(path)
        if actual and actual != declared:
            return actual, True
    return declared, False


# ---------------------------------------------------------------------------
# Filename parsing
# ---------------------------------------------------------------------------

@dataclass
class MediaFile:
    """Decomposed media filename for JSON/pair matching."""

    path: Path
    base_stem: str       # stem with (N) stripped
    number: Optional[int]  # N from (N), or None
    suffix: str          # ".HEIC" (preserves original case)
    is_edited: bool
    clean_stem: str      # base_stem with edited suffix stripped


def parse_media_filename(path: Path) -> MediaFile:
    """Decompose a media filename into its parts.

    Handles Google Takeout duplicate numbering (IMG_0107(1).HEIC)
    and edited suffixes (-已編輯, -edited, …).
    """
    stem = path.stem
    suffix = path.suffix

    m = DUPE_RE.match(stem)
    if m:
        base_stem = m.group(1)
        number: Optional[int] = int(m.group(2))
    else:
        base_stem = stem
        number = None

    is_edited = False
    clean_stem = base_stem
    for es in EDITED_SUFFIXES:
        if base_stem.endswith(es):
            clean_stem = base_stem[: -len(es)]
            is_edited = True
            break

    return MediaFile(
        path=path,
        base_stem=base_stem,
        number=number,
        suffix=suffix,
        is_edited=is_edited,
        clean_stem=clean_stem,
    )
