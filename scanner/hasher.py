"""SHA-256 and perceptual hash computation for all media formats.

Memory-footprint audit (#453)
-----------------------------

The hashing path holds the entire file in Python heap for image
formats (JPEG / PNG / HEIC / WebP / RAW) because all three downstream
operations — ``hashlib.sha256``, ``PIL.Image.open`` and
``rawpy.imread(io.BytesIO(...))`` — want a ``bytes`` buffer. This is
intentional: the single ``path.read_bytes()`` in ``compute_hashes`` was
the #446 fix that eliminated a double-read of every image and roughly
halved NAS scan time. Backing it out for RAW (e.g. mmap the SHA pass,
re-read for decode) would regress #446's gain — verified during the
#453 audit: ``rawpy`` has no zero-copy decode path and a fresh
``bytes(mm)`` materialisation costs the same RAM as ``read_bytes()``.

#591: the in-memory RAW path decodes those bytes via
``rawpy.imread(io.BytesIO(data))`` — rawpy 0.26.1 dropped the
module-level ``rawpy.open_buffer`` the older code called, so that call
dead-ended on ``AttributeError`` and silently re-read the file from disk
(3 touches per RAW). The single-read guarantee therefore holds for valid
camera RAW; a non-camera TIFF routed to the ``raw`` branch (#75) still
falls back to a path re-read (``_raw_preview_and_sizes(str(path))``) so it
skips cleanly rather than crashing.

#826: that in-memory decode now also yields ``raw.sizes`` off the SAME
LibRaw handle. The path used to open LibRaw twice per RAW file — once for
the embedded preview, once more purely for the sensor dimensions — which
cost 0.34-0.38 s per file on 124-129 MB ProRAW DNGs with the bytes already
in RAM, on the pipeline's most expensive pixel path.

The video path (``mp4`` / ``mov``) already streams via 64 KB chunks
in ``compute_sha256`` — peak heap is ~64 KB regardless of file size.
No code change needed for videos; mmap would not reduce the working
set further (both rely on the kernel page cache for the actual I/O).

Net memory ceiling per hash worker:
  - video:   ~64 KB (chunked)
  - image:   one full read (the file, plus a PIL decode buffer)

If the scan.workers spinner (#449) is pushed past 8 on a low-RAM box
with a RAW-heavy library, peak RAM during hashing scales linearly.
That headroom concern lives with #449's spinner cap (1-32), not with
the hasher implementation. See #453 closure note.
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Optional, Union

from scanner.dedup import HashResult
from scanner.exif import extract_pil_scoring_signals, parse_exif_date
from scanner.file_stamp import stamp_of_open
from scanner.grey_store import GREY_SIDE, GreyBytes
from scanner.media import is_type_in_file, is_type_of
from scanner.movie_digest import MovieDigest
from scanner.facts import Fingerprint
from scanner.picture_digest import picture_digest
from scanner.thumb_store import ThumbBytes
from scanner.thumbnail import (
    SCAN_ONLY,
    thumbnail_from_image,
    thumbnail_from_jpeg,
    turn_upright,
    with_transparency,
)

if TYPE_CHECKING:
    from scanner.walker import FileRecord


@dataclass
class ReadFailure:
    """Carries the exception that prevented a file read in :func:`read_for_record`.

    Kept separate from :class:`HashFailure` so callers can distinguish "we
    never even opened the file" (I/O error on read) from "we read the bytes
    but couldn't hash them" (decode failure).  The dispatcher in the
    read→compute pipeline passes ``ReadFailure`` through as the ``data``
    argument to :func:`compute_from_bytes`, which maps it to a
    :class:`HashFailure` for the standard skip path.
    """

    exc_type: str
    exc_msg: str

try:
    from PIL import Image, ImageStat
    import imagehash
    _HASH_AVAILABLE = True
except ImportError:
    _HASH_AVAILABLE = False

try:
    import rawpy
    _RAWPY_AVAILABLE = True
except ImportError:
    _RAWPY_AVAILABLE = False

try:
    from scanner import heif
    heif.register()
    _HEIF_AVAILABLE = True
except ImportError:
    _HEIF_AVAILABLE = False


# #526 — version token for the per-file hash *recipe* (what
# ``compute_hashes`` / ``run_hash_for_record`` produce and how long it takes).
# Folded into ``scan_worker.hash_pool_fingerprint`` so the #486 auto-pool
# calibration cache invalidates when the recipe changes — otherwise a cached
# thread/process pick (and the grouping micro-rates) measured under an old
# recipe would silently mis-project. BUMP this whenever the per-file hash work
# changes in a way that shifts its cost: e.g. adding/removing a hash from the
# 7-tuple (sha256, phash, dhash, mean_color, raw_date, px_w, px_h — dHash was
# #517), changing decode/resize, or swapping the imagehash size. Purely a
# cache-keying token; the value is opaque, only equality matters.
# "2" (#569) — added Image.draft JPEG shrink-on-load before convert(); the
# decode resolution (and so the phash bits, marginally) changed.
# "3" (#786) — JPEG hash-stage now also extracts scoring signals
# (exif_date/exif_tag_count/gps_present/xmp_derived) from the already-open
# PIL image, added as an 8th return element; per-file JPEG cost shifts
# (adds EXIF/XMP parsing, removes the exiftool round-trip downstream).
# "4" (#822 + #826) — one bump covering two recipe moves: EXIF Orientation is
# now applied before phash/dhash on every path that carries it (#822), and the
# RAW path opens LibRaw once and reduces the embedded preview to the JPEG
# path's working resolution before hashing (#826). Both change hash VALUES for
# the files they affect; an Orientation-1 non-RAW file is bit-identical to
# recipe "3" (pinned by tests/test_hasher.py::TestHashRecipeParity).
# "5" — a ninth element, the 32×32 grey population std-dev ``phash_quality``
# (a contrast scalar the grouping gate reads, see scanner/dedup.py
# ``_phash_quality_ok``). Hash VALUES are unchanged (the parity test still
# pins recipe-"3" values); per-file cost is one extra LANCZOS resize.
# "6" — an eleventh element, the 128x128 grey signature grey128 (GROUPING 11),
# taken from the FULL-resolution luma. Hash VALUES unchanged (pHash, dHash, mean
# colour and rgb32 still come from the drafted RGB image); per-file cost: one
# luma-only full decode for JPEG (+19 ms measured on 12-24 MP).
#
# What the bump does and does NOT do: this token is consumed by exactly one
# code path — ``scan_runner.hash_pool_fingerprint`` (core/app_service/
# scan_runner.py:271-278) — so bumping it invalidates the #486 calibration
# cache and nothing else. NOTHING keys stored manifest rows to it. An existing
# manifest keeps its recipe-"3" hashes with no staleness signal, so its rotated
# pairs stay ungrouped until the user re-scans that library; the two changes are
# folded into ONE bump so that re-scan is needed once, not twice.
# "7" — the picture fingerprint (scanner/picture_digest.py), a 13th return
# element. No hash VALUE changes. Measured per file with the bytes in memory:
# JPEG 3 ms, DNG 26 ms, HEIC 3 ms, PNG 2 ms.
# "8" — the fingerprint also holds what people wrote (scanner/written.py). No hash VALUE
# changes. Facts that were kept for scripts/scan_replay.py without it are refused: they
# would say that nothing is lost.
# "9" — a damaged EXIF field counts as not read with Pillow 13.1 too. With 13.0 nothing
# changes, but what 13.1 read before this is wrong for such a file and must not be used.
#
# Since R-SCAN-26 a scan does not read an unchanged file again, and what an earlier one read
# is thrown away when this number changes. Count it up whenever a file can give another
# answer; tests/test_read_recipe.py asks for that.
HASH_RECIPE_VERSION = "9"

# Shrink-on-load target shared by every pixel path, so RAW and JPEG hash at the
# same working resolution (#569 chose it; #826 pointed the RAW path at it).
# For a 4032×3024 JPEG libjpeg's DCT scaler picks 1/8 → ~504 px on the long
# side; for a 8064×6048 ProRAW embedded preview, ~1008 px.
_DRAFT_TARGET = (256, 256)


# The cancel signal of the scan this worker belongs to. Per thread, because a
# thread pool and a process pool set it the same way (their initializer runs in
# the thread that does the work), and one scan's signal must not reach another's.
_worker = threading.local()

# 16 chunks = 1 MB: about 0.1 s on a slow NAS, and too rare to cost speed.
_CANCEL_CHECK_CHUNKS = 16


class ReadCancelled(Exception):
    """The scan was cancelled while this file was being read."""


def init_hash_worker(cancel) -> None:
    """Pool initializer: ``cancel`` (anything with ``is_set()``)
    stops a long read."""
    _worker.cancel = cancel


def _stop_if_cancelled() -> None:
    """Raise :class:`ReadCancelled` when the scan of this worker is cancelled."""
    cancel = getattr(_worker, "cancel", None)
    if cancel is not None and cancel.is_set():
        raise ReadCancelled("scan cancelled")


def compute_sha256(path: Path) -> str:
    """SHA-256 of the file at ``path``, see :func:`_sha256_of`."""
    with open(path, "rb") as handle:
        return _sha256_of(handle)


def _sha256_of(handle: BinaryIO, movie: MovieDigest | None = None) -> str:
    """Stream-compute SHA-256 of an open file in 64 KB chunks. ``movie`` hears the same
    chunks, so a video is read once for both.

    Raises :class:`ReadCancelled` when the worker's scan is cancelled: a video
    of many GB must not be read to its end for a result nobody wants (#1036)."""
    h = hashlib.sha256()
    for n, chunk in enumerate(iter(lambda: handle.read(65536), b"")):
        if n % _CANCEL_CHECK_CHUNKS == 0:
            _stop_if_cancelled()
        h.update(chunk)
        if movie is not None:
            movie.feed(chunk)
    return h.hexdigest()


# A file that changed so shortly before it is read may change again right after, without
# another time to show for it. So nobody relies on its stamp.
_SETTLED_NS = 10 * 10**9


def _stamped(record: "FileRecord", handle: BinaryIO) -> "FileRecord":
    """``record`` with what the system says about the file that is open."""
    seen = os.fstat(handle.fileno())
    created = getattr(seen, "st_birthtime_ns", seen.st_ctime_ns)
    stamp = stamp_of_open(handle.fileno())
    if stamp is not None and abs(time.time_ns() - stamp.changed_ns) < _SETTLED_NS:
        stamp = None
    return replace(record, mtime_ns=seen.st_mtime_ns, file_id=(seen.st_ino, created), size=seen.st_size, stamp=stamp)


def _believed(record: "FileRecord", header: bytes) -> "FileRecord":
    """``record`` without a stamp when the bytes that were read are not of its type.

    A program was copying the file into the folder when the scan looked for its type. The
    next scan has to look again: with a stamp, it would believe the wrong type for good."""
    return record if is_type_of(record.path, header, record.file_type) else replace(record, stamp=None)


def _streamed(handle: BinaryIO, file_type: str) -> tuple[str, Fingerprint | None]:
    """``(SHA-256, fingerprint)`` of a file that is never held in memory."""
    if file_type not in ("mp4", "mov"):
        return _sha256_of(handle), None
    movie = MovieDigest()
    return _sha256_of(handle, movie), movie.digest()


def _phash_quality(img: "Image.Image") -> float:
    """Population std-dev of the 32×32 grey LANCZOS working image.

    This is the very image ``imagehash.phash`` hashes (it converts to L and
    resizes to 32×32 with LANCZOS), so the scalar measures how much contrast
    the pHash actually sees. A near-flat or near-black frame has a
    degenerate 64-bit pHash (imagehash's median split gives it popcount 32
    regardless) — this number is what lets the grouping gate tell it apart.
    Rounded to 2 dp.
    """
    grey = img.convert("L").resize((32, 32), Image.LANCZOS)
    return round(float(ImageStat.Stat(grey).stddev[0]), 2)


def _pixel_signature(img: "Image.Image") -> bytes:
    """32×32 RGB thumbnail as 3,072 raw bytes — the pixel-identity signature
    the EXACT gate in ``scanner/dedup.py`` compares (``_pixels_identical``).

    ``img`` must already be EXIF-oriented and RGB (the working image of
    :func:`_hashes_from_data`). Scan-time only: the signature rides on
    ``HashResult.rgb32`` and is NOT persisted to the manifest.
    """
    return img.resize((32, 32), Image.BOX).tobytes()


def _grey_signature(img: "Image.Image") -> bytes:
    """128x128 grey BOX thumbnail as 16,384 raw bytes: the structure half of
    the EXACT gate in ``scanner/dedup.py`` (``_grey_identical``). ``img`` must be
    EXIF-oriented and FULL resolution (RGB, or L from a luma decode). Scan-time
    only: spilled to a ``GreySigStore`` and never persisted to the manifest."""
    luma = img if img.mode == "L" else img.convert("L")  # no copy of a full-size L image
    return luma.resize((GREY_SIDE, GREY_SIDE), Image.BOX).tobytes()


def _grey_from_jpeg_bytes(data: bytes) -> Optional[bytes]:
    """GROUPING 11: the grey signature of a JPEG from a luma-only FULL decode.

    The drafted RGB working image (libjpeg shrink to ~1/4 or 1/8) is not
    comparable across decode routes: a drafted JPEG against a fully decoded HEIC
    or PNG pushed honest pairs over the block threshold (census 2026-11-08). A
    second decode of the same bytes, full size and luma only, separates them
    cleanly; measured ~19 ms median per 12-24 MP JPEG. EXIF orientation is
    applied as the RGB path applies it. ``None`` on decode failure.

    A damaged EXIF block costs the rotation here exactly as it does on the RGB
    path (:func:`scanner.thumbnail.turn_upright`), so the two signatures stay
    consistent."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.draft("L", im.size)
            turn_upright(im)
            return _grey_signature(im)
    except (OSError, ValueError, SyntaxError):
        return None


def _grey_for_route(
    file_type: str, is_jpeg: bool, img: "Image.Image", data: bytes, raw_grey: Optional[bytes]
) -> Optional[bytes]:
    """Pick the grey signature's decode route (GROUPING 11): RAW takes the luma
    of its embedded preview, or of the full postprocess, computed inside
    ``_raw_preview_and_sizes``; a JPEG takes a luma-only full decode of
    ``data``; every other format takes the working image, which is already a
    full decode for those formats (draft is a no-op)."""
    if file_type == "raw":
        return raw_grey
    if is_jpeg:
        return _grey_from_jpeg_bytes(data)
    return _grey_signature(img)


def _thumbnail_or_none(make, source) -> bytes | None:
    """``make(source)``, or ``None`` when the thumbnail cannot be made. A
    thumbnail is an extra: its failure must never cost a file its hashes."""
    try:
        return make(source)
    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001
        # Deliberately broad: Pillow reports a damaged file with whatever
        # its parser tripped on (OSError, SyntaxError, struct.error, ...),
        # and none of them may take the file's hashes down with it.
        return None


def _thumbnail_for_route(
    file_type: str,
    is_jpeg: bool,
    img: Image.Image,
    data: bytes,
    raw_thumb: bytes | None,
) -> bytes | None:
    """The review thumbnail of the picture, by decode route.

    * RAW — made inside the single LibRaw open (``_raw_preview_and_sizes``).
    * JPEG / MPO — one more reduced decode of the bytes in memory: the
      working image is drafted to :data:`_DRAFT_TARGET`, which is smaller
      than a thumbnail for most cameras.
    * Everything else (PNG, WebP, HEIC) — from the decoded working image,
      shrunk IN PLACE, so the caller must be done with ``img``.
    """
    if file_type == "raw":
        return raw_thumb
    if is_jpeg:
        return _thumbnail_or_none(thumbnail_from_jpeg, data)
    return _thumbnail_or_none(thumbnail_from_image, img)


def _hashes_from_data(
    path: Path, file_type: str, data: bytes
) -> tuple[str, Optional[str], Optional[str], Optional[str], Optional[str], Optional[int], Optional[int], Optional[dict], Optional[float], Optional[bytes], Optional[bytes], bytes | None, bytes | None]:
    """Derive ``(sha256, phash, dhash, mean_color, raw_date, px_w, px_h, inmemory_signals, phash_quality, rgb32, grey128, thumb, picture)``
    from bytes that have already been read off disk.

    ``phash_quality`` (recipe "5") is :func:`_phash_quality` of the working
    image; ``None`` whenever ``phash`` is ``None``.

    ``rgb32`` is :func:`_pixel_signature` of the working image (3,072 bytes);
    ``None`` for video and whenever the image did not decode. Scan-time only,
    never persisted to the manifest.

    ``grey128`` (recipe "6") is the 16,384-byte full-resolution grey signature
    routed by :func:`_grey_for_route`; ``None`` exactly when ``rgb32`` is ``None``.

    ``thumb`` is the review thumbnail (JPEG bytes, :mod:`scanner.thumbnail`)
    routed by :func:`_thumbnail_for_route`; ``None`` when ``phash`` is ``None``
    or the thumbnail could not be made. Scan-time only: the similarity number
    is read from it after grouping.

    ``picture`` is the fingerprint of the picture without its metadata
    (:mod:`scanner.picture_digest`); ``None`` when ``phash`` is ``None`` or the
    picture could not be fingerprinted. Scan-time only.

    This is the single implementation used by both :func:`compute_hashes`
    (which reads the bytes) and :func:`compute_from_bytes` (which receives
    them from the bounded read→compute queue).  Only call for non-video/gif/skip
    types; callers must stream video SHA separately via :func:`compute_sha256`.

    ``inmemory_signals`` (#786) is the scoring-signal dict from
    :func:`scanner.exif.extract_pil_scoring_signals` for formats in
    :data:`_INMEMORY_EXIF_TYPES`, else ``None`` — those formats route
    entirely around the exiftool queue in ``scan_runner._route_outcome``.
    """
    sha = hashlib.sha256(data).hexdigest()

    if not _HASH_AVAILABLE:
        return sha, None, None, None, None, None, None, None, None, None, None, None, None

    img: Optional[Image.Image] = None
    raw_date: Optional[str] = None
    px_w: Optional[int] = None
    px_h: Optional[int] = None
    inmemory_signals: Optional[dict] = None
    raw_grey: Optional[bytes] = None  # RAW only: set by _raw_preview_and_sizes
    raw_thumb: bytes | None = None  # RAW only: set by _raw_preview_and_sizes
    picture: Image.Image | None = None  # set only for a picture with transparency
    digest: bytes | None = None  # the picture's fingerprint
    is_jpeg = False  # set by the non-RAW branch from PIL's format

    if file_type == "raw":
        # #826 — ONE LibRaw open yields both the embedded preview and the true
        # sensor dimensions. The old shape opened LibRaw twice per file (once
        # in _load_raw_preview_from_bytes, once more just for raw.sizes); on
        # this library's iPhone ProRAW DNGs (124–129 MB, 8064×6048) the two
        # opens alone cost 0.34–0.38 s per file with the bytes already in RAM.
        # #591 — the in-memory source is a fresh io.BytesIO over the bytes we
        # already read (rawpy 0.26.1 has no module-level open_buffer); no disk
        # re-read.
        img, px_w, px_h, raw_grey, raw_thumb = _raw_preview_and_sizes(io.BytesIO(data))
        if img is None:
            # In-memory decode failed (genuine LibRaw error / non-camera TIFF
            # routed to 'raw', #75) — retry from the path so the file still
            # skips cleanly. Same recipe on both routes.
            img, fallback_w, fallback_h, raw_grey, raw_thumb = _raw_preview_and_sizes(str(path))
            if px_w is None:
                px_w, px_h = fallback_w, fallback_h
        digest = picture_digest(data)
        # True sensor dimensions come from rawpy metadata, never from the
        # embedded preview — on ProRAW the preview is the full 8064×6048 frame,
        # on other bodies it can be a small thumbnail; neither is authoritative.
        # RAW EXIF dates are not reliably readable via PIL — caller uses exiftool.
    else:
        try:
            with Image.open(io.BytesIO(data)) as pil_img:
                # GROUPING 11: the scanner types any FF D8 file as "jpeg", and
                # an MPO (multi-picture JPEG) is drafted the same way, so both
                # take the luma-only full decode for the grey signature.
                is_jpeg = pil_img.format in ("JPEG", "MPO")
                # Extract date BEFORE convert() — that creates a new image without EXIF.
                raw_date = _raw_exif_date(pil_img)
                # #786 — same constraint: the fuller scoring-signal pass
                # must also run before convert() destroys EXIF/XMP.
                if file_type in _INMEMORY_EXIF_TYPES:
                    inmemory_signals = extract_pil_scoring_signals(pil_img)
                # True dimensions — read BEFORE draft() mutates the reported size.
                px_w, px_h = pil_img.size
                # #569 — libjpeg DCT shrink-on-load: decode JPEG/MPO directly at
                # ~1/4 resolution (a no-op on PNG/WebP/HEIC/RAW). phash (32×32),
                # dhash (9×8) and the 1×1 mean-color all downsample far below
                # 256px, so this is pHash-safe — A/B on 597 real JPEGs: 0 over the
                # grouping threshold, 0 group-membership flips — while cutting JPEG
                # decode ~4×. The win lands on warm re-scans (~5–6×) and
                # compute-bound hardware; a read-bound first scan is unchanged.
                pil_img.draft("RGB", _DRAFT_TARGET)
                # #822 — apply EXIF Orientation BEFORE hashing. Without it a
                # copy whose rotation was baked into its pixels (an export, an
                # edit, a messenger re-save) hashes differently from its
                # EXIF-rotated original, so the pair misses the near-duplicate
                # tier entirely — a false negative that reports nothing. 19.4 %
                # of this library carries a non-identity Orientation tag.
                # Runs AFTER the EXIF reads above, which need the original tags.
                # In place: an Orientation-1 file (the common case) costs
                # nothing extra against the #453 per-worker RAM ceiling. A
                # damaged EXIF block leaves the un-rotated pixels to hash.
                # The fingerprint reads the tag too: turning the picture clears it.
                digest = picture_digest(data, pil_img)
                turn_upright(pil_img)
                img = pil_img.convert("RGB")
                img.load()
                # The thumbnail alone needs the transparency.
                if pil_img.has_transparency_data:
                    picture = with_transparency(pil_img)
        except (OSError, ValueError):
            img = None

    if img is None:
        return sha, None, None, None, raw_date, None, None, inmemory_signals, None, None, None, None, None
    try:
        tiny = img.resize((1, 1), Image.LANCZOS)
        mc = tiny.getpixel((0, 0))[:3]
        phash = str(imagehash.phash(img))
        hashes = (
            sha,
            phash,
            str(imagehash.dhash(img)),
            f"{mc[0]},{mc[1]},{mc[2]}",
            raw_date,
            px_w,
            px_h,
            inmemory_signals,
            _phash_quality(img),
            _pixel_signature(img),
            _grey_for_route(file_type, is_jpeg, img, data, raw_grey),
        )
    except (ValueError, TypeError):
        # #470 — preserve px_w / px_h measured before the phash compute attempt.
        # Wiping them to None would force scoring._score_resolution to 0.0 even
        # though the dimensions are known and valid; phash failure shouldn't
        # cascade into a fake resolution-zero penalty.
        return sha, None, None, None, raw_date, px_w, px_h, inmemory_signals, None, None, None, None, None
    # After the hashes on purpose: the thumbnail may shrink ``img`` in place.
    thumb = _thumbnail_for_route(file_type, is_jpeg, picture or img, data, raw_thumb)
    return (*hashes, thumb, digest)


def compute_hashes(
    path: Path, file_type: str
) -> tuple[str, Optional[str], Optional[str], Optional[str], Optional[str], Optional[int], Optional[int], Optional[dict], Optional[float], Optional[bytes], Optional[bytes], bytes | None, bytes | None]:
    """Single file read: ``(sha256, phash, dhash, mean_color, raw_exif_date, width, height, inmemory_signals, phash_quality, rgb32, grey128, thumb, picture)``.

    ``rgb32`` is the 32×32 RGB pixel signature (3,072 bytes) for the EXACT
    pixel-identity gate; ``None`` for video/skip and on decode failure.
    ``grey128`` is the 128×128 grey signature (16,384 bytes) for the same gate;
    ``None`` exactly when ``rgb32`` is.
    ``thumb`` is the review thumbnail as JPEG bytes (:mod:`scanner.thumbnail`);
    ``None`` for video/gif/skip, on decode failure, or when it could not be made.
    ``picture`` is the fingerprint of the picture without its metadata
    (:mod:`scanner.picture_digest`), with the same ``None`` cases.

    All values are derived from one in-memory read — no extra file open.
    For tests and probes: a scan goes through :func:`run_hash_for_record` or the
    :func:`read_for_record` / :func:`compute_from_bytes` pair.
    ``dhash`` is a second, independent perceptual hash (gradient/brightness
    based, complementary to pHash's DCT) used by the dedup confidence vote
    (#517); ``None`` whenever ``phash`` is ``None``.
    ``width``/``height`` are the pixel dimensions of the image (or ``None``
    for video/skip and on decode failure).  For RAW files the true sensor
    dimensions are read from ``raw.sizes`` via rawpy (not the embedded thumbnail).
    ``mean_color`` is the average RGB via a 1×1 LANCZOS downscale.
    ``raw_date_str`` is ``None`` for RAW/video; callers pass those to exiftool.
    ``inmemory_signals`` (#786) is non-``None`` only for formats in
    :data:`_INMEMORY_EXIF_TYPES` (JPEG) — the scoring-signal dict that lets
    the scan pipeline skip the exiftool queue for those files entirely.
    For videos SHA-256 is streamed in 64 KB chunks so large files never load into RAM.
    """
    if file_type in ("mp4", "mov", "gif", "skip"):
        with path.open("rb") as handle:
            sha, digest = _streamed(handle, file_type)
        return sha, None, None, None, None, None, None, None, None, None, None, None, digest

    # Single read: delegate all hash computation to _hashes_from_data.
    return _hashes_from_data(path, file_type, path.read_bytes())


# Formats where PIL is the primary decoder and a missing pHash unambiguously
# means decode-failure:
#   - GIF excluded: compute_hashes always returns phash=None for GIF
#     (intentional early-return at scanner/hasher.py:53), so flagging
#     phash=None as corruption false-positives 100% of the time (#75).
#   - RAW excluded: rawpy is the decoder, and rawpy fails on legitimate
#     non-camera-RAW TIFFs (Photoshop / scanner output) — flagging
#     those as corrupt drops real user files from the manifest (#75).
_IMAGE_TYPES = frozenset(("jpeg", "heic", "png", "webp"))

# #786 — formats whose scoring signals (exif_date/exif_tag_count/gps_present/
# xmp_derived) come from this in-memory PIL pass instead of exiftool.
# scan_runner._route_outcome checks HashResult.inmemory_signals (populated
# only for these types) to skip the exif_queue entirely for them. HEIC stays
# on exiftool: pillow-heif exposes no "xmp" info key for any real fixture in
# this repo's corpus (unlike the JPEG plugin), so xmp_derived parity can't be
# verified against real data — see the #786 PR discussion.
_INMEMORY_EXIF_TYPES = frozenset(("jpeg",))


@dataclass
class HashFailure:
    """Marker returned by :func:`run_hash_for_record` when a file cannot
    be hashed. Carries the exception type name + message so the caller
    can append to its ``skipped`` log without re-deriving the failure
    reason.

    Used for both raised exceptions (``compute_hashes`` failed) and
    silent decode failures (``compute_hashes`` returned with
    ``phash=None`` for an image-typed file). The latter is surfaced as
    ``exc_type="ImageDecodeError"`` so the user-visible log line stays
    distinguishable from a real Python exception trace.
    """

    exc_type: str
    exc_msg: str


def run_hash_for_record(
    idx: int, record: "FileRecord"
) -> tuple[int, Union[HashResult, HashFailure, None]]:
    """Pure compute path for one ``FileRecord``.

    Returns ``(idx, outcome)`` where ``outcome`` is one of:

    * :class:`HashResult` — happy path, record was hashed successfully
    * :class:`HashFailure` — reading or hashing raised OR returned
      ``phash=None`` for a format where that means decode-failure
      (see :data:`_IMAGE_TYPES`)
    * ``None`` — currently unused; reserved for caller-driven skip
      signals (e.g. cancel-flag short-circuit, which lives in the
      dispatch closure, not here)

    The ``idx`` is passed through unchanged so the caller can map
    out-of-order completions back to the original input ordering.
    This function is intentionally side-effect-free and picklable so
    it can be submitted to either a ``ThreadPoolExecutor`` (current
    use) or a ``ProcessPoolExecutor`` (planned, see follow-up to #486).
    """
    try:
        _stop_if_cancelled()  # a file handed over before the cancel is not read
        return compute_from_bytes(*read_for_record(idx, record))
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # One bad file must never abort the whole scan — caller logs + skips.
        return idx, HashFailure(type(exc).__name__, str(exc))


def read_for_record(
    idx: int, record: "FileRecord"
) -> "tuple[int, FileRecord, bytes | None | ReadFailure]":
    """READ stage: load raw bytes for ``record`` without any decoding.

    Returns ``(idx, record, data)``; for an image, ``record`` is a copy that
    carries the file's ``mtime_ns``, ``file_id`` and ``size``. ``data`` is:

    * ``None``              — video/gif/skip; no bytes to read (SHA will be
                             streamed from disk in :func:`compute_from_bytes`).
    * ``bytes``             — image data ready for :func:`_hashes_from_data`.
    * :class:`ReadFailure`  — I/O error; :func:`compute_from_bytes` converts
                             this to a :class:`HashFailure` for the skip path.

    The ``idx`` is passed through unchanged so the compute stage can scatter
    results back to ``hash_results[idx]`` — preserving the original walk order
    that :func:`~scanner.dedup.classify` relies on for deterministic group IDs.
    """
    if record.file_type in ("mp4", "mov", "gif", "skip"):
        return idx, record, None
    try:
        with record.path.open("rb") as handle:
            # Taken from the open file, before the read: a file replaced
            # during the scan can then never pass as the one hashed here.
            stamped = _stamped(record, handle)
            data = handle.read()
            return idx, _believed(stamped, data), data
    except OSError as exc:
        return idx, record, ReadFailure(type(exc).__name__, str(exc))


def compute_from_bytes(
    idx: int, record: "FileRecord", data: "bytes | None | ReadFailure"
) -> "tuple[int, HashResult | HashFailure | None]":
    """COMPUTE stage: derive all hash fields from pre-read ``data``.

    Counterpart to :func:`read_for_record` in the bounded read→compute
    pipeline.  Mirrors the outcome contract of :func:`run_hash_for_record`:

    * :class:`HashResult`  — happy path.
    * :class:`HashFailure` — read failed, or decode failed on an image type.
    * ``None``             — (unused; reserved for caller-driven skip signals).

    Video/gif/skip files arrive with ``data=None`` and have their SHA
    streamed from disk here (same single-read guarantee as the fused path —
    the file is only opened once in the pipeline, just at a different stage).
    """
    if isinstance(data, ReadFailure):
        return idx, HashFailure(data.exc_type, data.exc_msg)

    try:
        if data is None:
            # video/gif/skip: stream SHA from path, no perceptual hashes.
            with open(record.path, "rb") as handle:
                record = _stamped(record, handle)
                if is_type_in_file(record.path):
                    record = _believed(record, handle.peek(12))
                sha256, picture = _streamed(handle, record.file_type)
            phash = dhash = mean_color = raw_date = px_w = px_h = inmemory_signals = None
            phash_quality = rgb32 = grey128 = thumb = None
        else:
            (
                sha256, phash, dhash, mean_color, raw_date, px_w, px_h, inmemory_signals,
                phash_quality, rgb32, grey128, thumb, picture,
            ) = _hashes_from_data(record.path, record.file_type, data)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        return idx, HashFailure(type(exc).__name__, str(exc))

    if record.file_type in _IMAGE_TYPES and phash is None:
        return idx, HashFailure(
            "ImageDecodeError",
            "image file could not be decoded (truncated or corrupt)",
        )
    pil_date = parse_exif_date(raw_date) if raw_date else None
    return idx, HashResult(
        record=record,
        sha256=sha256,
        phash=phash,
        dhash=dhash,
        mean_color=mean_color,
        exif_date=pil_date,
        pixel_width=px_w,
        pixel_height=px_h,
        inmemory_signals=inmemory_signals,
        phash_quality=phash_quality,
        rgb32=rgb32,
        grey128=GreyBytes(grey128) if grey128 is not None else None,
        thumb=ThumbBytes(thumb) if thumb is not None else None,
        picture_digest=picture,
    )


def _raw_exif_date(img: "Image.Image") -> Optional[str]:
    """Return the raw ``DateTimeOriginal`` string from a PIL image's EXIF, or None.

    Checks ExifIFD (sub-IFD 0x8769) first, then falls back to main IFD tag 306
    (DateTime).  No parsing — returns the raw "YYYY:MM:DD HH:MM:SS" string so
    that callers can use their own date-parsing logic.
    """
    try:
        exif = img.getexif()
        exif_ifd = exif.get_ifd(0x8769)          # ExifIFD sub-IFD
        raw = exif_ifd.get(36867) or exif.get(36867) or exif.get(306)  # DateTimeOriginal / DateTime
        return str(raw) if raw else None
    except Exception:  # pylint: disable=broad-exception-caught
        return None


def compute_phash(path: Path, file_type: str) -> Optional[str]:
    """Compute a 64-bit perceptual hash for image files.

    Returns None for videos and on any loading failure.

    Delegates to :func:`_hashes_from_data` — the SAME recipe
    :func:`compute_hashes` uses — so the two can never disagree. They used to
    have independent decode paths, and once #569 added ``Image.draft`` and #822
    added ``exif_transpose`` to the hash recipe only, this function silently
    diverged: it returned a different pHash for the same file, by up to 30 bits
    on an Orientation-6 JPEG. Delegating removes the divergence by construction
    rather than by keeping two implementations in step by hand.

    The cost is a wasted SHA-256 over bytes already in memory; this helper has
    no production caller (only tests and, indirectly, nothing else — the
    labelling harness uses :func:`_load_raw_preview` directly), so paying it is
    cheaper than the drift. Prefer :func:`compute_hashes` anywhere both hashes
    are wanted.
    """
    if not _HASH_AVAILABLE:
        return None
    if file_type in ("mp4", "mov", "gif", "skip"):
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return _hashes_from_data(path, file_type, data)[1]


def _load_raw_preview(path: Path) -> Optional[Image.Image]:
    """Load a PIL Image from a RAW file's embedded JPEG thumbnail (path-based).

    Falls back to full rawpy decode if no thumbnail is present.

    Returns the preview at FULL resolution and WITHOUT applying EXIF
    Orientation — that contract is relied on by ``compute_phash`` and by
    ``scripts/visual_gt/server.py`` (which sizes and orients the image itself).
    The hash path does not use this function: it goes through
    :func:`_raw_preview_and_sizes`, which opens LibRaw once (#826) and hashes
    an oriented, draft-reduced preview (#822).
    """
    if not _RAWPY_AVAILABLE:
        return None
    try:
        with rawpy.imread(str(path)) as raw:
            try:
                thumb = raw.extract_thumb()
                if thumb.format == rawpy.ThumbFormat.JPEG:
                    img = Image.open(io.BytesIO(thumb.data)).convert("RGB")
                    img.load()
                    return img
            except rawpy.LibRawNoThumbnailError:
                pass
            # Full decode fallback — slower but always works
            rgb = raw.postprocess(use_auto_wb=True, output_bps=8)
            return Image.fromarray(rgb).convert("RGB")
    except (OSError, ValueError, rawpy.LibRawError):
        return None


def _draft_equivalent_scale(size: "tuple[int, int]") -> int:
    """The reduction factor :meth:`Image.draft` would pick for ``size``.

    libjpeg's DCT scaler offers only 1/1, 1/2, 1/4 and 1/8, and PIL picks the
    largest of those that leaves the image at least :data:`_DRAFT_TARGET` on
    both axes. The RAW full-decode fallback has no JPEG to draft, so it
    reproduces the same factor with ``Image.reduce`` — the goal is one working
    RESOLUTION across both RAW routes, not bit-identical pixels (a demosaic and
    an embedded JPEG are different images by construction).
    """
    scale = min(size[0] // _DRAFT_TARGET[0], size[1] // _DRAFT_TARGET[1])
    for step in (8, 4, 2, 1):
        if scale >= step:
            return step
    return 1


def _raw_preview_from_jpeg_bytes(thumb_data: bytes) -> Optional[Image.Image]:
    """Decode an embedded RAW preview JPEG at hash working resolution, oriented.

    #826 — the embedded preview is NOT the small thumbnail the old comment
    assumed: on this library's iPhone ProRAW DNGs it is the full sensor frame
    (8064×6048 = 48.8 MP, 21–22 MB), so hashing it as-is ran phash/dhash on
    ~260× the pixels of a drafted 12 MP JPEG for no gain (phash reduces to
    32×32 regardless). It now goes through the same :data:`_DRAFT_TARGET`
    shrink-on-load the JPEG path uses.

    #822 — the preview carries the camera's Orientation in its own EXIF while
    its pixels are stored unrotated (measured across the sampled DNGs:
    ``raw.sizes.flip`` equals the preview's EXIF Orientation on every file), so
    ``turn_upright`` here is what applies ``sizes.flip``.
    """
    try:
        with Image.open(io.BytesIO(thumb_data)) as preview:
            preview.draft("RGB", _DRAFT_TARGET)
            # A damaged EXIF block in the preview costs the rotation: failing
            # here would send the caller to a 3.5-4.1 s full-sensor demosaic.
            turn_upright(preview)
            img = preview.convert("RGB")
            img.load()
            return img
    except (OSError, ValueError):
        return None


def is_no_raw(path: Path) -> bool:
    """LibRaw does not know this kind of file, such as a TIFF that no camera made. Any other
    failure can be one of the moment."""
    if not _RAWPY_AVAILABLE:
        return False
    try:
        with rawpy.imread(str(path)):
            return False
    except rawpy.LibRawFileUnsupportedError:
        return True
    except (OSError, ValueError, rawpy.LibRawError):
        return False


def _raw_preview_and_sizes(
    source: "io.BytesIO | str",
) -> "tuple[Optional[Image.Image], Optional[int], Optional[int], Optional[bytes], bytes | None]":
    """ONE LibRaw open → ``(hash-ready preview, sensor width, sensor height,
    grey signature, review thumbnail)``.

    The fifth value is the review thumbnail (:mod:`scanner.thumbnail`) of the
    same picture, made here for the same reason as the grey signature: the
    embedded preview bytes and the postprocessed frame exist only inside this
    one LibRaw open. ``None`` when it could not be made.

    GROUPING 11 — the fourth value is the 128x128 grey signature of the same
    picture at FULL resolution, taken before the working-resolution reduce: the
    luma of the embedded preview's full decode, or of the full postprocess on
    the fallback. It is computed here so LibRaw is still opened only once.

    #826 — replaces the old pair of opens (``_load_raw_preview_from_bytes`` for
    the preview, then a second ``rawpy.imread`` purely for ``raw.sizes``). The
    two opens alone cost 0.34–0.38 s per file on 124–129 MB ProRAW DNGs with
    the bytes already in RAM.

    ``source`` is either an ``io.BytesIO`` over already-read bytes (the normal
    single-read path — #446's single read, #591's ``imread``-over-BytesIO: rawpy
    0.26.1 has no module-level ``open_buffer``, and the dead call it replaced
    made the caller silently re-read the file from disk) or a ``str`` path (the
    degraded fallback, so both routes hash by the same recipe). Pass a FRESH
    ``io.BytesIO`` per call — a reused/non-zero-position buffer raises
    ``LibRawIOError``.

    Returns five ``None`` on any LibRaw failure (incl.
    ``LibRawFileUnsupportedError`` for a non-camera TIFF routed to ``raw``,
    #75), so the caller can fall back or skip the file cleanly.

    The full-decode fallback needs no ``exif_transpose``: LibRaw applies
    ``sizes.flip`` inside ``postprocess`` itself (measured — a ``flip=6`` DNG
    returns a portrait 8064×6048 array from an 8064×6048 landscape sensor).
    """
    if not _RAWPY_AVAILABLE:
        return None, None, None, None, None
    try:
        with rawpy.imread(source) as raw:
            px_w, px_h = raw.sizes.width, raw.sizes.height
            try:
                thumb = raw.extract_thumb()
                if thumb.format == rawpy.ThumbFormat.JPEG:
                    img = _raw_preview_from_jpeg_bytes(thumb.data)
                    if img is not None:
                        return (
                            img, px_w, px_h, _grey_from_jpeg_bytes(thumb.data),
                            _thumbnail_or_none(thumbnail_from_jpeg, thumb.data),
                        )
            except rawpy.LibRawNoThumbnailError:
                pass
            # Full decode fallback — slower but always works.
            rgb = raw.postprocess(use_auto_wb=True, output_bps=8)
            full = Image.fromarray(rgb).convert("RGB")
            grey = _grey_signature(full)  # full resolution, before the reduce below
            # Reduce to the SAME working resolution the preview route yields.
            # Without this a RAW with no embedded preview hashes at full sensor
            # resolution while its sibling with a preview hashes at ~1008 px —
            # one recipe with two answers, and the #826 A/B measured those two
            # resolutions up to 38 phash bits apart.
            factor = _draft_equivalent_scale(full.size)
            img = full.reduce(factor) if factor > 1 else full
            # ``full`` is free to shrink in place once ``img`` is a reduced
            # copy; when it IS the working image the thumbnail takes a copy.
            review = _thumbnail_or_none(
                lambda image: thumbnail_from_image(image, comment=SCAN_ONLY),
                full if factor > 1 else full.copy(),
            )
            return img, px_w, px_h, grey, review
    except (OSError, ValueError, AttributeError, rawpy.LibRawError):
        return None, None, None, None, None
