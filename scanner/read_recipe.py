"""How a scan reads a file, as one text: what was read by another recipe is read again.

``HASH_RECIPE_VERSION`` stands for the code. ``tests/test_read_recipe.py`` fails when that
code changes and somebody has not said whether the results change with it.
"""
from __future__ import annotations

import json

import imagehash
import numpy
import PIL
import pillow_heif
import rawpy

from scanner.dedup import HashResult
from scanner.fact_codec import FactCodec
from scanner.hasher import HASH_RECIPE_VERSION
from scanner.media_extract import MediaExtract
from scanner.walker import FileRecord

CODEC = FactCodec(HashResult, FileRecord, MediaExtract)


def read_recipe() -> str:
    """Not the version of exiftool: it updates itself every few weeks, and what a scan asks
    it for (dates, places, a few names) has not changed its meaning in many years."""
    return json.dumps({
        "hash_recipe": HASH_RECIPE_VERSION,
        "fields": CODEC.fields(),
        "decoders": [
            PIL.__version__, pillow_heif.__version__, pillow_heif.libheif_version(),
            list(rawpy.libraw_version), imagehash.__version__, numpy.__version__,
        ],
    })
