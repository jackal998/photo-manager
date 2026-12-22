"""Utilities for date extraction (EXIF and filesystem) and formatting.

This module centralizes date parsing/formatting and metadata extraction so the
rest of the app can depend on a single behavior. It uses best-effort parsing
and will not raise on errors; callers should expect `None` when data is not
available.
"""

from __future__ import annotations

from datetime import datetime
import os
from typing import Any

from loguru import logger

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None  # type: ignore

# Optional rawpy for RAW metadata (DNG)
try:  # pragma: no cover - optional dependency
    import rawpy  # type: ignore

    RAWPY_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    RAWPY_AVAILABLE = False

def get_filesystem_creation_datetime(path: str) -> datetime | None:
    """Best-effort file creation time.

    On Windows, `os.path.getctime` returns creation time. On other systems it may
    return ctime (metadata change). We accept that as a best-effort value.
    """
    try:
        ts = os.path.getctime(path)
        return datetime.fromtimestamp(ts)
    except (OSError, FileNotFoundError, ValueError) as ex:
        logger.debug("getctime failed for {}: {}", path, ex)
        return None


# pylint: disable-next=R0911,R0912,too-many-return-statements,too-many-branches
def get_exif_datetime_original(
    path: str,
) -> datetime | None:  # pylint: disable=too-many-return-statements,too-many-branches,R0911,R0912
    """Extract EXIF DateTimeOriginal if available via Pillow.

    Returns None if Pillow is unavailable or EXIF lacks the field.
    """
    if Image is None:
        return None

    try:
        with Image.open(path) as im:
            exif = getattr(im, "getexif", None)
            if not exif:
                return None
            data: Any = exif()
            if not data:
                return None
            # EXIF tag 36867 is DateTimeOriginal, 306 is DateTime
            val = data.get(36867) or data.get(306)
            if not val:
                return None
            # Common EXIF format: "YYYY:MM:DD HH:MM:SS"
            val_str = str(val)
            # Normalize common separators
            if len(val_str) >= 19 and val_str[4] == ":" and val_str[7] == ":":
                dt = datetime.strptime(val_str, "%Y:%m:%d %H:%M:%S")
            else:
                dt = datetime.fromisoformat(val_str.replace("/", "-").replace(".", ":"))
            return dt
    except Exception as ex:  # pylint: disable=broad-exception-caught
        # Broad on purpose (#1076): Pillow reports a damaged EXIF block with
        # whatever its parser tripped on, and the caller loads a whole
        # manifest: one such photo must not stop the others from opening.
        logger.debug("EXIF read failed for {}: {}", path, ex)
        # Try rawpy fallback for DNG if available
        try:
            if RAWPY_AVAILABLE and path.lower().endswith(".dng"):
                with rawpy.imread(path) as raw:  # type: ignore[attr-defined]
                    # rawpy metadata fields vary; try a few common ones
                    md = getattr(raw, "metadata", None)
                    # rawpy exposes .timestamp or .shooting_datetime across versions
                    ts = None
                    if md is not None:
                        ts = getattr(md, "timestamp", None) or getattr(
                            md, "shooting_datetime", None
                        )
                    if ts:
                        # ts may be datetime or epoch seconds
                        if isinstance(ts, datetime):
                            return ts
                        try:
                            return datetime.fromtimestamp(float(ts))
                        except Exception:  # pylint: disable=broad-exception-caught
                            return None
        except Exception as _ex:  # pragma: no cover  # pylint: disable=broad-exception-caught
            logger.debug("rawpy EXIF fallback failed for {}: {}", path, _ex)
        return None
