"""Generate qa/sandbox/ fixtures for the /qa-explore QA agent.

Idempotent: re-running with no flags is a no-op when each subdir already
contains the expected file count. Pass --force to regenerate everything.

Imports save_jpg from scripts/make_qa_images.py (sibling module).

Subdirs and contents:
  empty/             — 0 files (+ .gitkeep so the empty dir is committable)
  unique/            — 10 distinct synthetic JPEGs, distinct EXIF dates
  near-duplicates/   — 5 JPEG re-saves of one base image at varying quality
  corrupted/         — 1 truncated JPEG (real SOI header, mid-stream cut)
  huge/              — 1 ~50 MP JPEG (8000x6300 gradient)
  formats/           — 5 non-JPEG images: heic, png, gif, webp, tiff
  exif-edge/         — 6 JPEGs probing EXIF edge cases (timezone, sub-second,
                       fallback to CreateDate, fallback to DateTime tag,
                       zero-date sentinel, dash sentinel)
  format-dup/        — 2 files: same scene as JPG + HEIC (FORMAT_DUPLICATE)
  multi-source-a/    — 2 JPEGs (used with multi-source-b for priority test)
  multi-source-b/    — 3 JPEGs: 1 byte-identical to a/, 1 near-dup, 1 unique
  walker-exclusions/ — 2 JPEGs + sidecar.json + Thumbs.db + desktop.ini
                       (+ optional symlink_to_real.jpg when permitted —
                       see _ensure_walker_symlink)
                       (probes walker skip rules)
  videos/            — 2 minimal video stub files: dummy.mp4, dummy.mov
                       (just an ftyp box; SHA-256 + extension routing only —
                       no actual decodable video stream)
  live-photo/        — IMG_0001.HEIC + IMG_0001.MOV pair
                       (probes Live Photo pairing logic in walker/dedup)

  passenger-bridge-a/ + passenger-bridge-b/ — 2 + 1 drawn JPEGs: a balloon
                       that drifts over misty hills. The one in b/ is alike to
                       both in a/, which are not alike to each other (#538,
                       #544). See the README in a/.

Usage:
  python scripts/make_qa_sandbox.py [--force]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pillow_heif
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
from make_qa_images import save_jpg  # noqa: E402

pillow_heif.register_heif_opener()

REPO_ROOT = Path(__file__).resolve().parent.parent
SANDBOX = REPO_ROOT / "qa" / "sandbox"

EXPECTED_COUNTS = {
    "empty": 0,
    "unique": 10,
    "near-duplicates": 5,
    "corrupted": 1,
    "huge": 1,
    "formats": 5,
    "exif-edge": 6,
    "format-dup": 2,
    "multi-source-a": 2,
    "multi-source-b": 3,
    "walker-exclusions": 5,
    "videos": 2,
    "live-photo": 2,
    "passenger-bridge-a": 2,
    "passenger-bridge-b": 1,
    # #187: scoring-mixed exercises the per-dimension scoring wiring
    # end-to-end. 3 files at the root + 1 nested under Downloads/.
    # _content_files() ignores subdirectories, so EXPECTED_COUNTS counts
    # only the 3 root files; the recursive walker still sees all 4
    # during a real scan. Each file is a near-duplicate of one base
    # image but differs in a specific signal: GPS presence, filename
    # penalty, or path penalty. See make_scoring_mixed() docstring.
    "scoring-mixed": 3,
}


# Kept by --force, and not counted as fixture files.
_NOT_FIXTURES = {".gitkeep", "README.md"}


def _ensure_dir(name: str) -> Path:
    p = SANDBOX / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def _content_files(p: Path) -> list[Path]:
    """Regular (non-symlink) files in the fixture dir, excluding _NOT_FIXTURES.

    Symlinks are intentionally excluded from this tally so they don't
    inflate the per-fixture EXPECTED_COUNTS check. Currently only
    walker-exclusions/ uses a symlink, and it's optional (depends on
    platform privileges — see ``_ensure_walker_symlink``).
    """
    return [
        f for f in p.iterdir()
        if f.is_file()
        and not f.is_symlink()
        and f.name not in _NOT_FIXTURES
    ]


def _is_complete(name: str) -> bool:
    p = SANDBOX / name
    if not p.is_dir():
        return False
    return len(_content_files(p)) == EXPECTED_COUNTS[name]


def _clear(p: Path) -> None:
    """Remove every artifact under ``p`` except ``_NOT_FIXTURES``.

    Iterates ``iterdir()`` directly (not ``_content_files``) so symlinks
    are also unlinked — ``--force`` should produce a clean slate, not
    leave stale symlinks pointing at deleted-and-regenerated targets.
    """
    for f in p.iterdir():
        if f.name in _NOT_FIXTURES:
            continue
        f.unlink()


def _gradient_rgb(seed: int, w: int, h: int) -> np.ndarray:
    """Deterministic distinctive RGB gradient for a given seed."""
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 256, size=(3,))
    fx = float(rng.uniform(0.5, 4.0))
    fy = float(rng.uniform(0.5, 4.0))
    yy, xx = np.meshgrid(np.arange(h), np.arange(w), indexing="ij")
    arr = np.zeros((h, w, 3), dtype=np.float32)
    for c in range(3):
        arr[..., c] = (
            base[c]
            + 60 * np.sin(2 * np.pi * fx * xx / w + c)
            + 60 * np.cos(2 * np.pi * fy * yy / h + c * 0.7)
        )
    return np.clip(arr, 0, 255).astype(np.uint8)


def make_empty(force: bool) -> None:
    p = _ensure_dir("empty")
    keep = p / ".gitkeep"
    if not keep.exists():
        keep.touch()
    if force:
        _clear(p)
    print("  empty/            -> 0 files (+ .gitkeep)")


def make_unique(force: bool) -> None:
    name = "unique"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/           -> already complete (10 files), skipping")
        return
    _clear(p)
    for i in range(10):
        arr = _gradient_rgb(seed=1000 + i, w=320, h=240)
        out = p / f"unique_{i:02d}.jpg"
        save_jpg(Image.fromarray(arr), out, f"2024:01:{i + 1:02d} 12:00:00")
    print(f"  {name}/           -> 10 files")


def make_near_duplicates(force: bool) -> None:
    name = "near-duplicates"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/  -> already complete (5 files), skipping")
        return
    _clear(p)
    base = Image.fromarray(_gradient_rgb(seed=42, w=640, h=480))
    qualities = [95, 88, 80, 72, 65]
    for i, q in enumerate(qualities):
        exif = base.getexif()
        exif[36867] = f"2024:02:01 1{i}:00:00"
        out = p / f"neardup_{i:02d}_q{q}.jpg"
        base.save(str(out), "JPEG", quality=q, exif=exif.tobytes())
    print(f"  {name}/  -> 5 files (qualities {qualities})")


def make_corrupted(force: bool) -> None:
    name = "corrupted"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/        -> already complete (1 file), skipping")
        return
    _clear(p)
    arr = _gradient_rgb(seed=7, w=200, h=150)
    tmp = p / "_full.jpg"
    Image.fromarray(arr).save(str(tmp), "JPEG", quality=90)
    full = tmp.read_bytes()
    tmp.unlink()
    out = p / "corrupted_truncated.jpg"
    out.write_bytes(full[:1024])
    print(f"  {name}/        -> 1 file (truncated to {out.stat().st_size} bytes)")


def make_huge(force: bool) -> None:
    name = "huge"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/             -> already complete (1 file), skipping")
        return
    _clear(p)
    W, H = 8000, 6300
    x_grad = (np.arange(W) * 255 / W).astype(np.uint8)
    y_grad = (np.arange(H) * 255 / H).astype(np.uint8)
    arr = np.zeros((H, W, 3), dtype=np.uint8)
    arr[..., 0] = x_grad[None, :]
    arr[..., 1] = y_grad[:, None]
    arr[..., 2] = 100
    out = p / "huge_50mp.jpg"
    save_jpg(Image.fromarray(arr), out, "2024:03:01 12:00:00")
    mp = (W * H) / 1e6
    mb = out.stat().st_size / 1e6
    print(f"  {name}/             -> 1 file ({W}x{H} = {mp:.1f}MP, {mb:.1f}MB)")


def _save_with_exif_date(img: Image.Image, path: Path, fmt: str,
                         date_str: str | None = None, **save_kwargs) -> None:
    """Save img in `fmt` (e.g. 'PNG', 'GIF', 'WEBP', 'TIFF', 'HEIF'),
    embedding DateTimeOriginal when date_str is provided. Some formats
    (GIF) don't support EXIF; for those we save without EXIF and the
    caller knows to expect None on read."""
    exif_bytes = b""
    if date_str is not None:
        exif = img.getexif()
        exif[36867] = date_str
        exif_bytes = exif.tobytes()
    if exif_bytes and fmt.upper() not in ("GIF",):
        img.save(str(path), format=fmt, exif=exif_bytes, **save_kwargs)
    else:
        img.save(str(path), format=fmt, **save_kwargs)


def make_formats(force: bool) -> None:
    name = "formats"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/         -> already complete (5 files), skipping")
        return
    _clear(p)
    base = Image.fromarray(_gradient_rgb(seed=2024, w=320, h=240))

    # HEIC — pillow-heif registered above
    _save_with_exif_date(base, p / "fmt_heic.heic", "HEIF",
                         date_str="2024:04:01 10:00:00")
    # PNG (lossless, supports EXIF)
    _save_with_exif_date(base, p / "fmt_png.png", "PNG",
                         date_str="2024:04:02 10:00:00")
    # GIF (no EXIF — palette mode)
    base.convert("P", palette=Image.Palette.ADAPTIVE).save(
        str(p / "fmt_gif.gif"), format="GIF")
    # WebP (supports EXIF)
    _save_with_exif_date(base, p / "fmt_webp.webp", "WEBP",
                         date_str="2024:04:04 10:00:00", quality=85)
    # TIFF (lossless, supports EXIF)
    _save_with_exif_date(base, p / "fmt_tiff.tif", "TIFF",
                         date_str="2024:04:05 10:00:00")
    print(f"  {name}/         -> 5 files (heic, png, gif, webp, tiff)")


def make_exif_edge(force: bool) -> None:
    name = "exif-edge"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/       -> already complete (6 files), skipping")
        return
    _clear(p)

    def _seeded(seed: int) -> Image.Image:
        return Image.fromarray(_gradient_rgb(seed=seed, w=200, h=150))

    # 1. Timezone offset suffix (parser strips after first 19 chars)
    save_jpg(_seeded(101), p / "tz_offset.jpg", "2024:05:01 09:30:00+09:00")

    # 2. Sub-second precision (parser truncates to second)
    save_jpg(_seeded(102), p / "subsecond.jpg", "2024:05:02 09:30:00.500")

    # 3. CreateDate only (no DateTimeOriginal) — exiftool fallback chain
    img3 = _seeded(103)
    exif3 = img3.getexif()
    exif3[36868] = "2024:05:03 09:30:00"  # CreateDate (DateTimeDigitized)
    img3.save(str(p / "createdate_only.jpg"), "JPEG",
              quality=95, exif=exif3.tobytes())

    # 4. DateTime tag 306 only (hasher.py:107-120 fallback target)
    img4 = _seeded(104)
    exif4 = img4.getexif()
    exif4[306] = "2024:05:04 09:30:00"  # DateTime
    img4.save(str(p / "datetime_tag_only.jpg"), "JPEG",
              quality=95, exif=exif4.tobytes())

    # 5. Zero-date sentinel "0000:..." — exif.py treats as None
    save_jpg(_seeded(105), p / "zero_date_sentinel.jpg",
             "0000:00:00 00:00:00")

    # 6. Dash sentinel "-" — exif.py treats as None
    save_jpg(_seeded(106), p / "dash_sentinel.jpg", "-")
    print(f"  {name}/       -> 6 files "
          f"(tz, subsec, createdate-only, datetime-only, zero, dash)")


def make_format_dup(force: bool) -> None:
    name = "format-dup"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/      -> already complete (2 files), skipping")
        return
    _clear(p)
    base = Image.fromarray(_gradient_rgb(seed=555, w=400, h=300))
    save_jpg(base, p / "scene_a.jpg", "2024:06:15 12:00:00")
    _save_with_exif_date(base, p / "scene_a.heic", "HEIF",
                         date_str="2024:06:15 12:00:00")
    print(f"  {name}/      -> 2 files (jpg + heic of same scene)")


def make_multi_source(force: bool) -> None:
    a_complete = _is_complete("multi-source-a")
    b_complete = _is_complete("multi-source-b")
    if not force and a_complete and b_complete:
        print("  multi-source-a/, multi-source-b/ -> already complete, skipping")
        return

    pa = _ensure_dir("multi-source-a")
    pb = _ensure_dir("multi-source-b")
    _clear(pa)
    _clear(pb)

    base1 = Image.fromarray(_gradient_rgb(seed=777, w=300, h=200))
    base2 = Image.fromarray(_gradient_rgb(seed=888, w=300, h=200))

    # In source A: two photos
    save_jpg(base1, pa / "shared.jpg", "2024:07:01 10:00:00")
    save_jpg(base2, pa / "a_only.jpg", "2024:07:02 10:00:00")

    # In source B:
    #   - shared.jpg byte-identical to a/shared.jpg (EXACT_DUPLICATE)
    #   - shared_neardup.jpg same scene re-saved (REVIEW_DUPLICATE candidate)
    #   - b_only.jpg unique to b
    import shutil
    shutil.copy2(pa / "shared.jpg", pb / "shared.jpg")
    base1.save(str(pb / "shared_neardup.jpg"), "JPEG", quality=70,
               exif=_exif_with_date("2024:07:01 10:00:01"))
    save_jpg(Image.fromarray(_gradient_rgb(seed=999, w=300, h=200)),
             pb / "b_only.jpg", "2024:07:03 10:00:00")
    print("  multi-source-a/ -> 2 files; multi-source-b/ -> 3 files "
          "(1 shared exact, 1 near-dup, 1 unique)")


def _exif_with_date(date_str: str) -> bytes:
    img = Image.new("RGB", (1, 1))
    exif = img.getexif()
    exif[36867] = date_str
    return exif.tobytes()


def make_walker_exclusions(force: bool) -> None:
    name = "walker-exclusions"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/ -> already complete (5 files), skipping base regen")
        # Even when the 5 base files are intact, the optional symlink may
        # be absent (gitignored, missing on a fresh clone, removed by an
        # earlier --force). Try to add it idempotently.
        _ensure_walker_symlink(p)
        return
    _clear(p)

    # Two real photos that SHOULD be picked up
    save_jpg(Image.fromarray(_gradient_rgb(seed=311, w=200, h=150)),
             p / "real_photo_a.jpg", "2024:08:01 10:00:00")
    save_jpg(Image.fromarray(_gradient_rgb(seed=312, w=200, h=150)),
             p / "real_photo_b.jpg", "2024:08:02 10:00:00")

    # Things the walker should skip (per walker.py / test_walker.py)
    (p / "real_photo_a.jpg.json").write_text(
        '{"title":"Google Takeout sidecar","photoTakenTime":'
        '{"timestamp":"1722499200"}}', encoding="utf-8")
    (p / "Thumbs.db").write_bytes(b"\x00" * 64)  # placeholder
    (p / "desktop.ini").write_text(
        "[.ShellClassInfo]\nIconFile=icon.ico\n", encoding="utf-8")
    print(f"  {name}/ -> 5 files (2 photos + .json sidecar "
          "+ Thumbs.db + desktop.ini)")
    _ensure_walker_symlink(p)


def _ensure_walker_symlink(p: Path) -> None:
    """Create ``walker-exclusions/symlink_to_real.jpg`` → ``real_photo_a.jpg``
    if not already present and the platform permits symlink creation.

    This is the layer-3 companion to ``tests/test_walker.py`` lines 50/75 —
    those layer-1 tests verify ``scan_sources()`` skips symlinks directly;
    this fixture lets ``s09_walker_exclusions`` verify the same behaviour
    end-to-end through the GUI scan worker.

    Symlink creation requires SeCreateSymbolicLink on Windows (Developer
    Mode or admin-elevated shell). When unavailable we silently fall
    through; s09 detects the symlink's absence at scan time and skips
    that branch of its assertion list. CI on ``windows-latest`` runners
    has the privilege by default — verified via the layer-1 tests passing
    on CI without the local skip we see on dev machines.

    The symlink is gitignored — Git stores symlinks as text files
    containing the target path on Windows clones unless ``core.symlinks``
    is enabled, which would silently de-symlink the fixture for some
    contributors and break the test. Generating it at fixture time
    avoids that class of confusion entirely.
    """
    link = p / "symlink_to_real.jpg"
    target = p / "real_photo_a.jpg"
    if link.is_symlink() or link.exists():
        return  # already present, idempotent
    if not target.is_file():
        # Base fixture not yet built — caller must run --force first.
        return
    try:
        # Relative target so the link works regardless of where the
        # checkout lives on disk.
        link.symlink_to(target.name)
    except OSError as exc:
        # Most common cause: Windows without SeCreateSymbolicLink.
        # Other possibilities: read-only filesystem, broken target.
        # All are non-fatal for fixture build — s09 falls back to
        # asserting only the name-based exclusions.
        print(f"  walker-exclusions/symlink_to_real.jpg -> "
              f"could not create symlink ({exc.__class__.__name__}); "
              "layer-3 symlink check will be skipped on this machine")
        return
    print(f"  walker-exclusions/symlink_to_real.jpg -> "
          "created symlink to real_photo_a.jpg")


def _minimal_mp4_box(brand: bytes) -> bytes:
    """Build a minimal valid ftyp box.

    Layout: size(4) + 'ftyp'(4) + major_brand(4) + minor_version(4) +
    compatible_brand(4) = 20 bytes. Enough for exiftool to identify
    the format; no actual video stream is included, so date reads
    return None — exactly the UNDATED-video edge case we want.
    """
    if len(brand) != 4:
        raise ValueError("brand must be exactly 4 bytes")
    body = brand + b"\x00\x00\x02\x00" + brand  # major + minor + 1 compat
    box_size = (4 + 4 + len(body)).to_bytes(4, "big")
    return box_size + b"ftyp" + body


def make_videos(force: bool) -> None:
    name = "videos"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/          -> already complete (2 files), skipping")
        return
    _clear(p)
    (p / "dummy.mp4").write_bytes(_minimal_mp4_box(b"isom"))
    (p / "dummy.mov").write_bytes(_minimal_mp4_box(b"qt  "))
    print(f"  {name}/          -> 2 files (minimal ftyp-only mp4 + mov)")


def make_scoring_mixed(force: bool) -> None:
    """Generate the #187 scoring fixture — files that exercise distinct
    scoring dimensions end-to-end through the scan pipeline.

    Four near-duplicate JPEGs from one base image (so the scanner groups
    them via pHash) but differing in scoring signals so the scorer can
    discriminate:

      scoring_clean.jpg            — baseline (clean name, GPS, full path)
      Copy of scoring_clean.jpg    — filename penalty (regex hits "copy")
      scoring_no_gps.jpg           — GPS absent (gps_present=False)
      Downloads/scoring_clean.jpg  — path penalty (segment "Downloads")

    All four share content + DateTimeOriginal, so any cross-file score
    delta is attributable to the named dimension only — the test in
    s42_scoring.py asserts on those deltas directly. The Downloads/
    file is in a subdirectory so it appears to the recursive walker as
    a distinct path even though basename matches scoring_clean.jpg
    (different stems anyway across the four files for pair_cluster
    purposes — see scanner/walker.py).

    Idempotent: skips when _content_files() shows 3 root files
    (subdirectories like Downloads/ are not counted as content files).
    """
    name = "scoring-mixed"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/    -> already complete (3 root files), skipping")
        return
    # Custom clear that recurses into Downloads/ — the default _clear()
    # calls f.unlink() on every iterdir() entry, which raises on
    # directories. The scoring-mixed fixture is the only sandbox dir
    # with a real subdirectory, so handle the recursion here rather
    # than complicating _clear() for the general case.
    for f in p.iterdir():
        if f.name == ".gitkeep":
            continue
        if f.is_dir():
            for child in f.iterdir():
                child.unlink()
            f.rmdir()
        else:
            f.unlink()

    # Base image: distinctive seed + 640×480 so it shares the
    # near-duplicates fixture's resolution (avoids accidental
    # cross-fixture pHash collisions; pHash is content-based so the
    # different seed is what keeps these in their own group).
    base = Image.fromarray(_gradient_rgb(seed=187, w=640, h=480))

    # Helper — write JPEG with the dimensions, DateTimeOriginal, and
    # optional GPS embedded. GPS uses the EXIF GPS sub-IFD (0x8825)
    # in the format PIL accepts: tuple of floats for DMS components.
    # exiftool reads this as ``EXIF:GPSLatitude`` which is what
    # batch_read_extracts checks for the gps_present signal.
    #
    # NB: ``base.getexif()`` is cached on the Image, so calling
    # ``with_gps=False`` after ``with_gps=True`` would inherit the
    # earlier GPS state. We rebuild the image from the source pixels
    # each call to guarantee a fresh Exif object.
    def _write_jpeg(path: Path, *, with_gps: bool) -> None:
        img = Image.fromarray(_gradient_rgb(seed=187, w=640, h=480))
        exif = img.getexif()
        exif[36867] = "2024:08:01 12:00:00"  # DateTimeOriginal
        if with_gps:
            gps = exif.get_ifd(0x8825)
            gps[1] = "N"                       # GPSLatitudeRef
            gps[2] = (37.0, 46.0, 0.0)         # GPSLatitude (DMS)
            gps[3] = "W"                       # GPSLongitudeRef
            gps[4] = (122.0, 25.0, 0.0)        # GPSLongitude (DMS)
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(path), "JPEG", quality=90, exif=exif.tobytes())

    _write_jpeg(p / "scoring_clean.jpg", with_gps=True)
    _write_jpeg(p / "Copy of scoring_clean.jpg", with_gps=True)
    _write_jpeg(p / "scoring_no_gps.jpg", with_gps=False)
    _write_jpeg(p / "Downloads" / "scoring_clean.jpg", with_gps=True)

    print(f"  {name}/    -> 4 files across 2 dirs (GPS / filename / path test)")


def make_live_photo(force: bool) -> None:
    name = "live-photo"
    p = _ensure_dir(name)
    if not force and _is_complete(name):
        print(f"  {name}/      -> already complete (2 files), skipping")
        return
    _clear(p)
    base = Image.fromarray(_gradient_rgb(seed=1234, w=320, h=240))
    _save_with_exif_date(base, p / "IMG_0001.HEIC", "HEIF",
                         date_str="2024:09:01 14:30:00")
    (p / "IMG_0001.MOV").write_bytes(_minimal_mp4_box(b"qt  "))
    print(f"  {name}/      -> 2 files (IMG_0001.HEIC + IMG_0001.MOV pair)")


def _balloon_over_hills(step: int) -> Image.Image:
    """A red balloon over misty hills, 480x320. From one ``step`` to the next it
    drifts down to the right; nothing else moves.

    The numbers were searched for, by the distances in
    qa/sandbox/passenger-bridge-a/README.md. Measure again after any change.
    The hills are soft on purpose: with more detail in the picture, the scan
    would also join the first and the last one as "same scene, the camera moved
    a little", and the bridge would not be needed.
    """
    w, h = 480, 320
    # In heights of the picture, so x goes from 0 to 1.5.
    y, x = np.meshgrid((np.arange(h) + 0.5) / h, (np.arange(w) + 0.5) / h, indexing="ij")

    def paint(under: np.ndarray, colour: tuple[int, int, int], inside: np.ndarray, blur: float) -> np.ndarray:
        cover = (1 / (1 + np.exp(-inside / blur)))[..., None]
        return under * (1 - cover) + np.array(colour) * cover

    down = np.clip(y / 0.6, 0, 1)[..., None]
    picture = np.array([92, 128, 176]) * (1 - down) + np.array([236, 206, 178]) * down
    glow = np.exp(-((x - 0.6) ** 2 + (y - 0.26) ** 2) / (2 * 0.51 ** 2))
    picture = picture + glow[..., None] * np.array([56, 32, -16])
    for top, height, waves, start, colour in (
        (0.53, 0.09, 1.17, 5.72, (164, 162, 172)),
        (0.68, 0.05, 0.78, 0.48, (116, 126, 140)),
        (0.85, 0.06, 0.81, 3.57, (62, 78, 86)),
    ):
        ridge = top + height * np.sin(2 * np.pi * waves * x + start)
        picture = paint(picture, colour, y - ridge, blur=0.04)
    centre_x, centre_y = 0.5 + 0.07 * step, 0.29 + 0.03 * step
    picture = paint(picture, (176, 52, 40), 0.042 - np.hypot(x - centre_x, y - centre_y), blur=0.0025)
    return Image.fromarray(np.clip(np.rint(picture), 0, 255).astype(np.uint8))


def make_passenger_bridge(force: bool) -> None:
    """The #538 case: b/scene_bridge is alike to both files in a/, and those two
    are not alike to each other. So one group holds two files that stay."""
    names = ("passenger-bridge-a", "passenger-bridge-b")
    if not force and all(map(_is_complete, names)):
        print("  passenger-bridge-a/, passenger-bridge-b/ -> already complete, skipping")
        return
    pa, pb = map(_ensure_dir, names)
    _clear(pa)
    _clear(pb)
    # No date: both that stay are UNDATED. The better quality makes scene_right the
    # largest file, and so the Ref, whatever the version of libjpeg.
    for path, step, quality in (
        (pa / "scene_left.jpg", -1, 88),
        (pb / "scene_bridge.jpg", 0, 88),
        (pa / "scene_right.jpg", 1, 93),
    ):
        _balloon_over_hills(step).save(str(path), "JPEG", quality=quality)
    print("  passenger-bridge-a/ -> 2 files; passenger-bridge-b/ -> 1 file")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate qa/sandbox/ fixtures")
    parser.add_argument("--force", action="store_true",
                        help="Regenerate all fixtures even if already present")
    args = parser.parse_args()

    SANDBOX.mkdir(parents=True, exist_ok=True)
    print(f"Writing fixtures to: {SANDBOX}")
    make_empty(args.force)
    make_unique(args.force)
    make_near_duplicates(args.force)
    make_corrupted(args.force)
    make_huge(args.force)
    make_formats(args.force)
    make_exif_edge(args.force)
    make_format_dup(args.force)
    make_multi_source(args.force)
    make_walker_exclusions(args.force)
    make_videos(args.force)
    make_live_photo(args.force)
    make_scoring_mixed(args.force)
    make_passenger_bridge(args.force)
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
