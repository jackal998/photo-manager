"""Layer-1 tests for :mod:`infrastructure.image_service` (#622 Phase 1).

Covers:
- _ByteBudgetLRUCache byte-budget eviction logic (bytes interface)
- Two-tier split (thumb vs preview cache) independence
- DNG embedded JPEG fast path via rawpy.extract_thumb
- PREVIEW_RECIPE_VERSION disk cache path namespace
- Legacy disk cache migration (wipe on first launch)
- _compute_cache_budgets RAM probe integration
- bytes return contract: get_thumbnail / get_preview return valid JPEG bytes
- Full-res OOM semaphore: caps concurrent rawpy.postprocess() at 2
"""

from __future__ import annotations

import hashlib
import io
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from PIL import Image as PILImage

import infrastructure.image_service as svc_mod
from scanner.thumbnail import DRAFT_UNDERSHOOT
from infrastructure.image_service import (
    PREVIEW_RECIPE_VERSION,
    ImageService,
    _ByteBudgetLRUCache,
    _FULLRES_DECODE_SEM,
    _PLACEHOLDER_JPEG,
    _SHELL_GETIMAGE_FLAG_ATTEMPTS,
    _SIIGBF_THUMBNAILONLY,
    _compute_cache_key,
)


# ── Helpers ──────────────────────────────────────────────────────────────


def _make_jpeg(w: int = 4, h: int = 4, color: tuple[int, int, int] = (80, 80, 80)) -> bytes:
    """Return minimal JPEG bytes for a w×h solid-color image."""
    pil = PILImage.new("RGB", (w, h), color=color)
    buf = io.BytesIO()
    pil.save(buf, "JPEG", quality=85)
    return buf.getvalue()


# ── _ByteBudgetLRUCache ──────────────────────────────────────────────────


class TestByteBudgetLRU:
    def test_eviction_when_over_byte_budget(self):
        """Inserting items that sum to > budget triggers LRU eviction.

        Real failure mode: without eviction the cache grows unbounded,
        eventually OOMing on large DNG libraries (the #590 regression class
        re-applied to the preview cache).
        """
        jpeg_a = _make_jpeg()
        jpeg_b = _make_jpeg()

        # Budget tight enough that only one item fits
        cache = _ByteBudgetLRUCache(budget_bytes=len(jpeg_a))

        cache.put("a", jpeg_a)
        assert cache.get("a") is not None

        cache.put("b", jpeg_b)
        # "a" should have been evicted (budget exceeded)
        assert cache.get("a") is None
        assert cache.get("b") is not None

    def test_get_moves_item_to_mru_position(self):
        """Accessing a key promotes it to MRU so it survives the next eviction.

        Real failure mode: an LRU that doesn't update access order would evict
        recently-accessed items, causing unnecessary cache misses (flicker) for
        images the user is actively viewing.
        """
        jpeg_a = _make_jpeg()
        jpeg_b = _make_jpeg()
        jpeg_c = _make_jpeg()

        # Budget fits two items
        cache = _ByteBudgetLRUCache(budget_bytes=len(jpeg_a) * 2)

        cache.put("a", jpeg_a)
        cache.put("b", jpeg_b)
        # Touch "a" → now MRU; "b" becomes LRU
        cache.get("a")
        # Adding "c" should evict "b", not "a"
        cache.put("c", jpeg_c)

        assert cache.get("a") is not None, "MRU item 'a' should survive eviction"
        assert cache.get("b") is None, "LRU item 'b' should be evicted"
        assert cache.get("c") is not None

    def test_total_bytes_never_negative(self):
        """Removing all items must not leave total_bytes negative.

        A negative total would defeat the budget guard and allow unbounded growth.
        """
        cache = _ByteBudgetLRUCache(budget_bytes=100_000)
        jpeg = _make_jpeg()
        cache.put("x", jpeg)
        # Simulate rapid put of same key
        cache.put("x", jpeg)
        assert cache.total_bytes >= 0

    def test_clear_evicts_all_entries_and_resets_total_bytes(self):
        """clear() must drop every entry AND reset _total_bytes to 0 so the
        budget accountant doesn't drift. #616 — RAM not released across
        manifest reloads is the user-visible symptom."""
        cache = _ByteBudgetLRUCache(budget_bytes=100_000)
        jpeg = _make_jpeg()
        cache.put("a", jpeg)
        cache.put("b", jpeg)
        cache.put("c", jpeg)
        assert cache.total_bytes > 0
        assert cache.get("a") is not None

        cache.clear()

        assert cache.get("a") is None
        assert cache.get("b") is None
        assert cache.get("c") is None
        assert cache.total_bytes == 0

    def test_clear_is_safe_on_empty_cache(self):
        """clear() on an empty cache must not raise — it's the default
        state on first construction, and an unconditional clear() on
        manifest unload should be a no-op there."""
        cache = _ByteBudgetLRUCache(budget_bytes=100_000)
        cache.clear()
        assert cache.total_bytes == 0

    def test_thumb_vs_preview_split_independent(self):
        """Filling the thumb tier must not evict from the preview tier.

        Real failure mode: a shared cache would evict preview images when
        thumbnails are bulk-loaded during grid rendering — causing full-res
        preview flicker as the user scrolls the result tree.
        """
        jpeg_preview = _make_jpeg(8, 8)
        jpeg_thumb1 = _make_jpeg()
        jpeg_thumb2 = _make_jpeg()

        # Use the real ImageService's two separate caches with a known budget
        svc = ImageService.__new__(ImageService)
        svc._thumb_cache = _ByteBudgetLRUCache(len(jpeg_thumb1))   # fits 1 item
        svc._preview_cache = _ByteBudgetLRUCache(100_000)

        svc._preview_cache.put("pv_key", jpeg_preview)
        svc._thumb_cache.put("th_key_1", jpeg_thumb1)
        # Overflowing the thumb cache:
        svc._thumb_cache.put("th_key_2", jpeg_thumb2)

        # Preview cache is untouched
        assert svc._preview_cache.get("pv_key") is not None, (
            "preview cache evicted by thumb overflow — caches must be independent"
        )

    def test_image_service_clear_cache_clears_both_tiers(self):
        """ImageService.clear_cache() must clear both _thumb_cache AND
        _preview_cache so RAM from the previous manifest is fully
        released on unload (#616). Clearing only one tier would leak
        whichever side held the larger working set."""
        svc = ImageService.__new__(ImageService)
        svc._thumb_cache = _ByteBudgetLRUCache(100_000)
        svc._preview_cache = _ByteBudgetLRUCache(100_000)
        jpeg = _make_jpeg()
        svc._thumb_cache.put("th", jpeg)
        svc._preview_cache.put("pv", jpeg)
        assert svc._thumb_cache.get("th") is not None
        assert svc._preview_cache.get("pv") is not None

        svc.clear_cache()

        assert svc._thumb_cache.get("th") is None
        assert svc._preview_cache.get("pv") is None
        assert svc._thumb_cache.total_bytes == 0
        assert svc._preview_cache.total_bytes == 0


# ── Bytes return contract ────────────────────────────────────────────────


class TestBytesContract:
    def test_get_image_bytes_returns_jpeg(self, tmp_path):
        """get_thumbnail / get_preview must return bytes that start with the
        JPEG SOI marker (0xFF 0xD8).

        Real failure mode: any code path that returned None or a QImage object
        would cause _ImageTask.run() to pass a non-bytes value to _bytes_to_qimage,
        raising TypeError deep in Qt signal dispatch and silently breaking preview.
        """
        svc = ImageService.__new__(ImageService)
        svc._disk_path = tmp_path
        svc._versioned_disk_path = tmp_path / f"v{PREVIEW_RECIPE_VERSION}"
        svc._versioned_disk_path.mkdir()
        svc._thumb_cache = _ByteBudgetLRUCache(10_000_000)
        svc._preview_cache = _ByteBudgetLRUCache(10_000_000)
        svc._pillow_available = True
        svc._pillow_heif_available = False
        svc._rawpy_available = False

        jpeg = _make_jpeg(64, 64, color=(100, 150, 200))
        jpeg_path = tmp_path / "test_photo.jpg"
        jpeg_path.write_bytes(jpeg)

        result = svc.get_thumbnail(str(jpeg_path), 128)

        assert isinstance(result, bytes), f"get_thumbnail must return bytes, got {type(result)}"
        assert result[:2] == b"\xff\xd8", "Result must start with JPEG SOI marker"

    def test_a_photo_with_damaged_exif_is_still_shown(self, tmp_path):
        """#1076: Pillow raises ``struct.error`` on an EXIF block cut short.
        It escaped the loader, so the review screen got a server error for a
        photo every viewer opens. The picture must come back as JPEG."""
        path = tmp_path / "cut.jpg"
        PILImage.new("RGB", (64, 48), (100, 150, 200)).save(
            path, "JPEG", dpi=(72, 72), exif=b"Exif\x00\x00II*\x00\x08"
        )

        shown = ImageService()._load_via_pillow_generic(str(path), 32)

        with PILImage.open(io.BytesIO(shown)) as image:
            assert image.size == (32, 24)

    def test_a_heic_holding_several_images_is_shown(self, tmp_path):
        """pillow-heif decodes such a file again on every ``load()``: resizing
        the opened image in place was undone and the loader returned nothing."""
        pytest.importorskip("pillow_heif").register_heif_opener()
        path = tmp_path / "burst.heic"
        first, second = (PILImage.new("RGB", (1600, 1200), c) for c in ("red", "blue"))
        first.save(path, "HEIF", save_all=True, append_images=[second])

        shown = ImageService()._load_via_pillow_generic(str(path), 512)

        with PILImage.open(io.BytesIO(shown)) as image:
            assert image.size == (512, 384)

    def test_get_preview_bytes_returns_jpeg(self, tmp_path):
        """get_preview also returns JPEG bytes (same contract as get_thumbnail)."""
        svc = ImageService.__new__(ImageService)
        svc._disk_path = tmp_path
        svc._versioned_disk_path = tmp_path / f"v{PREVIEW_RECIPE_VERSION}"
        svc._versioned_disk_path.mkdir()
        svc._thumb_cache = _ByteBudgetLRUCache(10_000_000)
        svc._preview_cache = _ByteBudgetLRUCache(10_000_000)
        svc._pillow_available = True
        svc._pillow_heif_available = False
        svc._rawpy_available = False

        jpeg = _make_jpeg(128, 128, color=(200, 100, 50))
        jpeg_path = tmp_path / "preview_photo.jpg"
        jpeg_path.write_bytes(jpeg)

        result = svc.get_preview(str(jpeg_path), 512)

        assert isinstance(result, bytes), f"get_preview must return bytes, got {type(result)}"
        assert result[:2] == b"\xff\xd8", "Result must start with JPEG SOI marker"

    def test_placeholder_returned_when_load_fails(self, tmp_path):
        """When source load fails, _PLACEHOLDER_JPEG (bytes) is returned —
        never None, never a QImage.

        Real failure mode: downstream _bytes_to_qimage would crash on None;
        cache.put would store None and report len(None) TypeError.
        """
        svc = ImageService.__new__(ImageService)
        svc._disk_path = tmp_path
        svc._versioned_disk_path = tmp_path / f"v{PREVIEW_RECIPE_VERSION}"
        svc._versioned_disk_path.mkdir()
        svc._thumb_cache = _ByteBudgetLRUCache(10_000_000)
        svc._preview_cache = _ByteBudgetLRUCache(10_000_000)
        svc._pillow_available = False
        svc._pillow_heif_available = False
        svc._rawpy_available = False

        # Non-existent path — load must fail gracefully
        result = svc.get_thumbnail("/nonexistent/photo.jpg", 128)

        assert isinstance(result, bytes), "Must return bytes even on load failure"
        assert result[:2] == b"\xff\xd8", "Placeholder must be valid JPEG"

    def test_full_res_decode_stays_under_byte_budget(self, tmp_path):
        """N concurrent size=0 (full-res) rawpy decodes are capped at 2 by
        _FULLRES_DECODE_SEM — at most 2 postprocess() calls may run concurrently.

        Real failure mode: without the semaphore, a 60 MP DNG with 4 concurrent
        preview requests allocates ~2.4 GB transiently, triggering OOM on
        systems with 8 GB RAM already partially consumed (#590 class).

        We verify the semaphore constrains concurrency to 2 by instrumenting
        a synthetic rawpy.postprocess() that blocks until released. We launch
        4 threads and assert the peak concurrent acquires never exceeds 2.

        Isolation note: patch("rawpy.imread") is applied ONCE at test scope and
        stopped after all threads finish. Patching inside each thread is unsafe —
        concurrent __enter__/__exit__ calls on the same patcher interleave and
        can leave rawpy.imread as a MagicMock after the test, leaking into
        subsequent tests that call rawpy.imread for real (e.g. test_scan_worker).
        """
        import numpy as np

        # Track peak concurrent acquires
        peak_concurrent = [0]
        current_concurrent = [0]
        lock = threading.Lock()
        barrier = threading.Barrier(4)  # 4 threads, all start together

        def fake_postprocess(**kwargs):
            # Synthetic "heavy decode" that measures concurrency
            with lock:
                current_concurrent[0] += 1
                peak_concurrent[0] = max(peak_concurrent[0], current_concurrent[0])
            try:
                # Small sleep to allow all threads to run inside postprocess
                import time
                time.sleep(0.05)
            finally:
                with lock:
                    current_concurrent[0] -= 1
            # Return a 48 MB synthetic RGB array (400×400×3)
            return np.zeros((400, 400, 3), dtype=np.uint8)

        def _make_rawpy_mock():
            raw = MagicMock()
            raw.extract_thumb.side_effect = svc_mod.LibRawNoThumbnailError("no thumb")
            raw.__enter__ = lambda s: s
            raw.__exit__ = MagicMock(return_value=False)
            raw.postprocess = fake_postprocess
            return raw

        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True
        svc._pillow_heif_available = False

        errors: list[Exception] = []

        def _run_decode():
            try:
                barrier.wait(timeout=5)  # All 4 threads launch together
                # size=0 triggers full-res path + semaphore acquire.
                # rawpy.imread is already patched at test scope (see below).
                result = svc._load_via_rawpy("/fake/photo.dng", 0)
                assert isinstance(result, bytes), f"Must return bytes, got {type(result)}"
            except Exception as ex:
                errors.append(ex)

        # Apply the patch ONCE at the test level, not inside each thread.
        # patch() is NOT thread-safe: concurrent __enter__/__exit__ on the same
        # patcher race each other and can leave rawpy.imread as a MagicMock
        # after the test ends (isolation leak into downstream tests).
        with patch("rawpy.imread", side_effect=lambda path, **kw: _make_rawpy_mock()):
            threads = [threading.Thread(target=_run_decode) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

        assert not errors, f"Decode threads raised: {errors}"
        assert peak_concurrent[0] <= 2, (
            f"_FULLRES_DECODE_SEM should cap concurrent postprocess() at 2, "
            f"but peak was {peak_concurrent[0]}"
        )


# ── DNG embedded JPEG fast path ──────────────────────────────────────────


class TestDngEmbeddedJpegFastPath:
    """Tests for _try_rawpy_embedded_thumb used in _load_via_rawpy.

    Monkeypatches rawpy to inject controlled thumb sizes — no real DNG file
    needed. The real failure modes are:
    - Using extract_thumb when it returns a too-small thumb → pixelated preview
    - Not falling back to postprocess when extract_thumb raises → blank preview
    """

    def _make_raw_mock_jpeg(self, width: int, height: int) -> MagicMock:
        """Mock rawpy raw object whose extract_thumb returns a JPEG of w×h."""
        import rawpy as _rawpy

        pil = PILImage.new("RGB", (width, height), color=(128, 128, 128))
        buf = io.BytesIO()
        pil.save(buf, "JPEG", quality=85)
        jpeg_bytes = buf.getvalue()

        thumb = SimpleNamespace(
            format=_rawpy.ThumbFormat.JPEG,
            data=jpeg_bytes,
        )
        raw = MagicMock()
        raw.extract_thumb.return_value = thumb
        return raw

    def _make_raw_mock_no_thumb(self) -> MagicMock:
        """Mock rawpy raw object whose extract_thumb raises LibRawNoThumbnailError."""
        from infrastructure.image_service import LibRawNoThumbnailError

        raw = MagicMock()
        raw.extract_thumb.side_effect = LibRawNoThumbnailError("no thumb")
        return raw

    def test_extract_thumb_used_when_large_enough(self):
        """When the embedded JPEG is ≥ viewport_cap in longest side,
        _try_rawpy_embedded_thumb returns bytes and postprocess is
        NOT called on the raw object.

        Real failure mode: always calling postprocess for DNG is ~10×
        slower than using the embedded JPEG; on a 100-DNG scan this
        adds minutes of preview latency.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        raw = self._make_raw_mock_jpeg(4000, 3000)
        result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=2048)

        assert result is not None, "Should use embedded JPEG when thumb is large enough"
        assert isinstance(result, bytes), "Must return bytes"
        assert result[:2] == b"\xff\xd8", "Must return valid JPEG"
        raw.postprocess.assert_not_called()

    def test_fallback_when_thumb_too_small(self):
        """When the embedded JPEG longest side < viewport_cap,
        _try_rawpy_embedded_thumb returns None so the caller falls
        through to postprocess.

        Real failure mode: using a sub-viewport thumb as the preview
        renders a pixelated/blurry image at native resolution — the bug
        this fast-path was designed to avoid introducing.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        raw = self._make_raw_mock_jpeg(800, 600)
        result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=2048)

        assert result is None, (
            "Should return None when thumb (800×600) < viewport_cap (2048), "
            "allowing caller to fall through to postprocess"
        )

    def test_fallback_when_no_thumbnail_error(self):
        """When LibRawNoThumbnailError is raised, return None gracefully.

        Real failure mode: propagating the exception would crash the preview
        load for every DNG without an embedded thumbnail (common for older
        camera models).
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        raw = self._make_raw_mock_no_thumb()
        result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=2048)

        assert result is None

    def test_viewport_cap_zero_uses_thumb_regardless_of_size(self):
        """viewport_cap=0 means full-res requested — use the embedded thumb
        regardless of its dimensions (it's the full-res escape hatch for
        the FullResViewerDialog).

        Real failure mode: applying the size check when cap==0 would
        always return None from extract_thumb and always force postprocess
        for the full-res viewer — defeating the fast path entirely.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        raw = self._make_raw_mock_jpeg(400, 300)  # small thumb
        result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=0)

        assert result is not None, (
            "With viewport_cap=0 (full-res), even a small embedded JPEG should be used"
        )
        assert isinstance(result, bytes)
        assert result[:2] == b"\xff\xd8"

    def _make_raw_mock_jpeg_with_orientation(
        self, pixel_width: int, pixel_height: int, orientation: int
    ) -> MagicMock:
        """Build a rawpy mock whose embedded JPEG carries a real EXIF
        Orientation tag. Distinct from ``_make_raw_mock_jpeg`` (which
        writes NO EXIF) — this one uses PIL so ``ImageOps.exif_transpose``
        has something to act on.
        """
        import rawpy as _rawpy

        pil_im = PILImage.new(
            "RGB", (pixel_width, pixel_height), color=(200, 100, 50)
        )
        buf = io.BytesIO()
        exif = pil_im.getexif()
        exif[0x0112] = orientation  # TIFF tag 0x0112 = Orientation
        pil_im.save(buf, format="JPEG", exif=exif.tobytes())

        thumb = SimpleNamespace(
            format=_rawpy.ThumbFormat.JPEG,
            data=buf.getvalue(),
        )
        raw = MagicMock()
        raw.extract_thumb.return_value = thumb
        return raw

    def test_exif_orientation_corrected_for_dng_thumb(self):
        """Embedded JPEG with Orientation=6 (rotate 90 CW, the iPhone
        portrait-grip case) must be transposed so the returned JPEG bytes
        decode to a landscape image (width > height).

        Real failure mode (the bug reported on 2026-06-10): PR #624's
        fast path called ``QImage.loadFromData`` which never reads the
        Orientation tag, so portrait-grip ProRAW DNGs displayed 90°
        rotated relative to Lightroom / File Explorer.

        Post-fix: PIL decode + ``ImageOps.exif_transpose`` swaps the
        dimensions according to the Orientation tag → 4000×3000 → passes.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        # Pixels written as 3000×4000 with Orientation=6.
        # After exif_transpose, the image should be 4000×3000 (landscape).
        raw = self._make_raw_mock_jpeg_with_orientation(
            pixel_width=3000, pixel_height=4000, orientation=6
        )
        result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=0)

        assert result is not None and isinstance(result, bytes)
        # Decode the returned JPEG to verify dimensions
        with PILImage.open(io.BytesIO(result)) as decoded:
            assert decoded.width > decoded.height, (
                f"DNG embedded JPEG with Orientation=6 must come out landscape "
                f"after exif_transpose; got {decoded.width}×{decoded.height}"
            )

    # ── #865 — draft-mode decode of the embedded JPEG ────────────────────

    @staticmethod
    @contextmanager
    def _spy_decode_calls():
        """Record ``draft`` / ``thumbnail`` / ``exif_transpose`` calls.

        Every wrapper DELEGATES to the real Pillow implementation — none of
        them is a stub. That matters: what these tests assert is the size
        libjpeg really decoded at, which a stub would fabricate.
        """
        from PIL import ImageOps as _ImageOps
        from PIL.JpegImagePlugin import JpegImageFile

        real_draft = JpegImageFile.draft
        real_thumbnail = PILImage.Image.thumbnail
        real_transpose = _ImageOps.exif_transpose
        calls = SimpleNamespace(draft=[], thumbnail=[], transpose=[])

        def draft(im, mode, size):
            before = im.size
            result = real_draft(im, mode, size)
            calls.draft.append(
                {"mode": mode, "size": size, "before": before, "after": im.size}
            )
            return result

        def thumbnail(im, size, *args, **kwargs):
            calls.thumbnail.append({"entry_size": im.size, "size": size})
            return real_thumbnail(im, size, *args, **kwargs)

        def exif_transpose(im, **kwargs):
            calls.transpose.append({"entry_size": im.size})
            return real_transpose(im, **kwargs)

        with (
            patch.object(JpegImageFile, "draft", draft),
            patch.object(PILImage.Image, "thumbnail", thumbnail),
            patch.object(_ImageOps, "exif_transpose", exif_transpose),
        ):
            yield calls

    def test_draft_reduces_decoded_size_before_thumbnail(self):
        """A 4096×3072 embedded JPEG at cap 1024 must be DECODED reduced.

        Real failure mode (#865): iPhone ProRAW embeds the full 48 MP sensor
        frame (8064×6048 — established in #826), while the viewport cap is
        2048. Without ``draft`` every preview click decodes all 48 MP,
        ``exif_transpose`` allocates a second 48 MP buffer, and LANCZOS
        shrinks 48 MP down to ~2 MP. That is the work the #622 box-2
        measurement is about (4.242× against a 5× bar at `a202282`).

        The assertion is on the size Pillow actually decoded at — not on
        whether a call happened — because a ``draft`` placed after
        ``exif_transpose`` would be called and do nothing (``load()`` has
        already run by then), which is exactly the bug this test must catch.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        raw = self._make_raw_mock_jpeg(4096, 3072)
        with self._spy_decode_calls() as calls:
            result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=1024)

        assert calls.draft, "draft() must be called on the embedded JPEG path"
        assert calls.draft[0]["before"] == (4096, 3072), (
            "draft must see the full embedded size before reducing it"
        )
        assert max(calls.draft[0]["after"]) <= 2048, (
            f"draft must reduce the decode for cap 1024; libjpeg reported "
            f"{calls.draft[0]['after']} after the call"
        )
        assert calls.thumbnail, "thumbnail() must still run"
        assert max(calls.thumbnail[0]["entry_size"]) <= 2048, (
            "the image handed to thumbnail must be the drafted one, not the "
            f"full 4096×3072; got {calls.thumbnail[0]['entry_size']}"
        )
        assert result is not None
        with PILImage.open(io.BytesIO(result)) as decoded:
            assert decoded.size == (1024, 768), (
                f"output geometry must be unchanged by the draft; got "
                f"{decoded.size}"
            )

    def test_draft_undershoot_takes_a_near_miss_to_the_next_step(self):
        """4032×3072-class frames must draft, not miss the step by 1.6 %.

        Real failure mode (#865 round 2, measured on the J: NAS library): the
        embedded frame of most files here is 4032×3024 against a 2048 cap.
        Half-scale is 2016 — 1.6 % under the cap — so an exact-cap draft
        request declines and the file decodes all 12.2 MP to paint 2048 px.
        66 of the 89 measured DNGs were in exactly that position, which is why
        the box-2 median did not move in the first re-measurement.

        ``_DRAFT_UNDERSHOOT`` buys that step. The cost is the output long edge
        landing at 2016 instead of 2048 — asserted here, because it is a real
        (if sub-pixel-at-175 %) change and must not drift silently.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        raw = self._make_raw_mock_jpeg(4032, 3024)
        with self._spy_decode_calls() as calls:
            result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=2048)

        assert calls.draft, "a 4032×3024 frame at cap 2048 must draft"
        assert max(calls.draft[0]["after"]) <= 2016, (
            f"the near-miss must be taken to half scale; libjpeg reported "
            f"{calls.draft[0]['after']}"
        )
        assert calls.transpose and max(calls.transpose[0]["entry_size"]) <= 2016, (
            "exif_transpose must run on the reduced image, not the 4032 one; "
            f"entered at {calls.transpose[0]['entry_size'] if calls.transpose else None}"
        )
        assert calls.thumbnail and max(calls.thumbnail[0]["entry_size"]) <= 2016
        assert result is not None
        with PILImage.open(io.BytesIO(result)) as decoded:
            assert decoded.size == (2016, 1512), (
                f"expected the half-scale output, got {decoded.size}"
            )
            assert max(decoded.size) <= 2048, "must never exceed the cap"
            assert max(decoded.size) >= 2048 * (1 - DRAFT_UNDERSHOOT), (
                "must never fall further under the cap than the declared "
                f"tolerance; got {decoded.size}"
            )

    def test_draft_declines_when_the_step_would_undershoot_too_far(self):
        """The other side of the tolerance: a 4.8 % undershoot is refused.

        3900×2925 at cap 2048 — half scale is 1950, which is 4.8 % under the
        cap, well past ``_DRAFT_UNDERSHOOT``. draft must decline, the image
        must decode at full size, and the output must land exactly on the cap.

        Real failure mode: a tolerance implemented as "always take the next
        step down" would silently ship previews at 1950 px, and every image
        whose half-scale is far below the cap would lose resolution for a
        speed-up nobody asked for. This is the false-positive half of the
        gate — without it the constant could be anything and no test would
        notice.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        raw = self._make_raw_mock_jpeg(3900, 2925)
        with self._spy_decode_calls() as calls:
            result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=2048)

        assert calls.draft, "draft is still called — it is what declines"
        assert calls.draft[0]["after"] == (3900, 2925), (
            f"a 4.8 % undershoot must be refused; draft reduced to "
            f"{calls.draft[0]['after']}"
        )
        assert calls.thumbnail and calls.thumbnail[0]["entry_size"] == (3900, 2925)
        assert result is not None
        with PILImage.open(io.BytesIO(result)) as decoded:
            assert decoded.size == (2048, 1536), (
                f"a declined draft must still land exactly on the cap; got "
                f"{decoded.size}"
            )

    def test_draft_preserves_exif_orientation(self):
        """Orientation=6 must still be applied after the draft.

        Real failure mode: ``draft`` has to run BEFORE ``exif_transpose``
        (``exif_transpose`` calls ``load()``, after which draft is a no-op),
        so the reordering this change makes puts the rotation downstream of a
        reduced decode. If the drafted image lost its EXIF block, portrait-grip
        ProRAW DNGs would render 90° rotated again — the PR #624 bug that
        ``exif_transpose`` was added to fix, reintroduced on exactly the files
        #865 speeds up.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        # 3072×4096 pixels + Orientation=6 → must come out landscape.
        raw = self._make_raw_mock_jpeg_with_orientation(
            pixel_width=3072, pixel_height=4096, orientation=6
        )
        with self._spy_decode_calls() as calls:
            result = svc._try_rawpy_embedded_thumb(raw, viewport_cap=1024)

        assert calls.draft, "the rotated sample must go through draft too"
        assert max(calls.draft[0]["after"]) <= 2048
        assert result is not None
        with PILImage.open(io.BytesIO(result)) as decoded:
            assert decoded.width > decoded.height, (
                f"Orientation=6 must still be applied after the draft; got "
                f"{decoded.width}×{decoded.height}"
            )
            assert max(decoded.size) <= 1024

    def test_too_small_thumb_falls_through_before_decoding(self):
        """The too-small fall-through is judged from the PRE-draft size, and
        now costs no decode at all.

        Two real failure modes in one gate, one per side of its value domain:

        * too small (1000 px at cap 2048) — must still return ``None`` so the
          caller falls through to ``postprocess``. Judging this AFTER the
          draft would be judging a reduced number.
        * large enough (3000 px at cap 2048) — must still be accepted. This is
          the half the issue calls out: a 3000 px thumb that draft would decode
          at 1500 px must not be mistaken for a sub-cap thumb, which would push
          every such DNG onto the slow full raw decode — the exact opposite of
          what #865 is for.

        The ``transpose == []`` assertion is the second improvement: today the
        size check sits after ``exif_transpose``, so a thumb that is about to
        be discarded is fully decoded and copied first. Moving the check above
        the decode makes the fall-through free.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        with self._spy_decode_calls() as small:
            too_small = svc._try_rawpy_embedded_thumb(
                self._make_raw_mock_jpeg(1000, 750), viewport_cap=2048
            )
        assert too_small is None, (
            "a 1000 px thumb at cap 2048 must still fall through to postprocess"
        )
        assert small.transpose == [], (
            "the discarded thumb must not be decoded/transposed first; "
            f"exif_transpose was entered with {small.transpose}"
        )

        with self._spy_decode_calls() as big:
            large_enough = svc._try_rawpy_embedded_thumb(
                self._make_raw_mock_jpeg(3000, 2250), viewport_cap=2048
            )
        assert large_enough is not None, (
            "a 3000 px thumb at cap 2048 is large enough and must be used"
        )
        assert big.transpose, "the accepted thumb still goes through exif_transpose"

    def test_draft_is_gated_on_the_viewport_cap(self):
        """draft runs for a capped request and never for a full-res one.

        Real failure mode: ``draft`` divides by the requested size
        (``scale = min(w // size[0], h // size[1])``), so an ungated
        ``draft("RGB", (0, 0))`` raises ``ZeroDivisionError`` into this
        method's blanket ``except``, which returns ``None``. The full-res
        viewer would silently lose the embedded fast path and pay a full
        ``raw.postprocess`` on every open — a regression with no error
        message anywhere.

        Both halves of the gate are asserted: the cap-0 side must not draft
        AND must keep every pixel, the capped side must draft.
        """
        svc = ImageService.__new__(ImageService)
        svc._rawpy_available = True
        svc._pillow_available = True

        with self._spy_decode_calls() as capped:
            svc._try_rawpy_embedded_thumb(
                self._make_raw_mock_jpeg(4096, 3072), viewport_cap=1024
            )
        assert capped.draft, "a capped request must draft"

        with self._spy_decode_calls() as full_res:
            result = svc._try_rawpy_embedded_thumb(
                self._make_raw_mock_jpeg(4096, 3072), viewport_cap=0
            )
        assert full_res.draft == [], (
            f"viewport_cap=0 (full-res) must never draft; got {full_res.draft}"
        )
        assert result is not None, (
            "the full-res request must still return the embedded JPEG"
        )
        with PILImage.open(io.BytesIO(result)) as decoded:
            assert decoded.size == (4096, 3072), (
                f"a full-res request must keep every pixel; got {decoded.size}"
            )


# ── PREVIEW_RECIPE_VERSION disk cache path ───────────────────────────────


class TestPreviewRecipeVersion:
    def test_disk_cache_path_under_version_dir(self, tmp_path):
        """The disk cache file must live under the versioned sub-directory.

        Real failure mode: writing to the legacy root path means a future
        recipe-version bump can't wipe the old cache without also deleting
        the new entries — cache poisoning on upgrade.
        """
        svc = ImageService.__new__(ImageService)
        svc._disk_path = tmp_path
        svc._versioned_disk_path = tmp_path / f"v{PREVIEW_RECIPE_VERSION}"
        svc._versioned_disk_path.mkdir()
        svc._thumb_cache = _ByteBudgetLRUCache(100_000)
        svc._preview_cache = _ByteBudgetLRUCache(100_000)
        svc._pillow_available = True
        svc._pillow_heif_available = False
        svc._rawpy_available = False

        jpeg = _make_jpeg(4, 4)

        # Stub _load_from_source to return known bytes
        with patch.object(svc, "_load_from_source") as mock_load:
            mock_load.return_value = jpeg

            # Request a thumbnail (side <= 256 → thumb tier)
            result = svc._get_image("/fake/photo.jpg", 128)

        assert isinstance(result, bytes)
        key = _compute_cache_key("/fake/photo.jpg", 128)
        expected_path = tmp_path / f"v{PREVIEW_RECIPE_VERSION}" / f"{key}.jpg"
        assert expected_path.exists(), (
            f"Disk cache file must be written to versioned path {expected_path}"
        )

    def test_legacy_thumbs_wiped_on_first_launch(self, tmp_path):
        """Legacy .jpg files directly under thumbs/ (not under v1/) are
        deleted when ImageService is initialised.

        Real failure mode: keeping legacy entries wastes disk space and may
        serve stale previews if the key format changed — the whole point
        of the version namespace.
        """
        # Seed two legacy files directly in thumbs/ root
        legacy_a = tmp_path / f"{'a' * 40}.jpg"
        legacy_b = tmp_path / f"{'b' * 40}.jpg"
        legacy_a.write_bytes(b"old-thumb-a")
        legacy_b.write_bytes(b"old-thumb-b")

        # A versioned subdir file must NOT be deleted
        v1_dir = tmp_path / "v1"
        v1_dir.mkdir()
        versioned = v1_dir / "ccc.jpg"
        versioned.write_bytes(b"v1-thumb")

        svc = ImageService.__new__(ImageService)
        svc._status_reporter = None
        svc._pending_status_msg = None
        svc._disk_path = tmp_path
        svc._migrate_legacy_disk_cache()

        assert not legacy_a.exists(), "Legacy root .jpg must be removed"
        assert not legacy_b.exists(), "Legacy root .jpg must be removed"
        assert versioned.exists(), "Versioned .jpg must NOT be removed"

    def test_recipe_version_constant_is_string_1(self):
        """PREVIEW_RECIPE_VERSION must be '1' in Phase 1.

        This is load-bearing: the disk cache path embeds the version string;
        changing it without bumping the constant causes stale-cache misses.
        """
        assert PREVIEW_RECIPE_VERSION == "1"


# ── Source-mtime cache-key freshness (Correction #11) ────────────────────


class _FakeClock:
    """Monotonic clock under test control — no sleeping for a 5 s TTL."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += float(seconds)


class _CountingStat:
    """Stat stub that counts calls and can change its answer mid-test."""

    def __init__(self, value: int = 111) -> None:
        self.value = value
        self.calls: list[str] = []

    def __call__(self, path: str) -> int:
        self.calls.append(path)
        return self.value


class TestMtimeStatCacheTTL:
    """The 5 s per-path stat TTL (#622 Phase 2).

    Every preview request folds the source mtime into its cache key, so before
    the TTL each request stat'd the source — a network round trip per request
    on a NAS, paid even when the decoded bytes were already in RAM. Requests
    arrive in bursts for one path (rapid clicks, the grid tile plus the single
    view), so the burst is what the TTL collapses.
    """

    def test_two_requests_inside_ttl_issue_one_stat(self):
        """Burst of requests for one path → exactly ONE stat.

        Real failure mode: clicking through a group on the NAS issues one SMB
        stat per preview request. Each is a network round trip in front of a
        cache hit that would otherwise be instant.
        """
        clock = _FakeClock()
        stat = _CountingStat(value=555)
        cache = svc_mod._MtimeStatCache(clock=clock, stat_fn=stat)

        first = cache.get("J:/nas/photo.dng")
        clock.advance(4.9)
        second = cache.get("J:/nas/photo.dng")

        assert first == 555 and second == 555
        assert len(stat.calls) == 1, (
            f"expected one stat inside the TTL, got {len(stat.calls)}"
        )

    def test_ttl_expiry_sees_external_edit(self):
        """After the TTL, the source is stat'd again and a changed mtime wins.

        Real failure mode this guards: the user re-exports a photo over the
        same filename (Lightroom / Photoshop writing back to the NAS). If the
        mtime were cached without expiry, the key would never change and the
        pane would serve the pre-edit pixels for the rest of the session.
        """
        clock = _FakeClock()
        stat = _CountingStat(value=100)
        cache = svc_mod._MtimeStatCache(clock=clock, stat_fn=stat)

        assert cache.get("J:/nas/photo.dng") == 100
        stat.value = 200  # the external edit
        clock.advance(5.1)

        assert cache.get("J:/nas/photo.dng") == 200
        assert len(stat.calls) == 2

    def test_distinct_paths_do_not_share_an_entry(self):
        """Two paths must never share one cached mtime.

        Real failure mode: a single-slot cache would hand file B the mtime of
        file A, so B's cache key would collide with a key computed for a
        different mtime — the pane would show one photo's pixels under the
        other's filename.
        """
        clock = _FakeClock()
        values = {"a.jpg": 11, "b.jpg": 22}
        cache = svc_mod._MtimeStatCache(clock=clock, stat_fn=lambda p: values[p])

        assert cache.get("a.jpg") == 11
        assert cache.get("b.jpg") == 22
        assert cache.get("a.jpg") == 11

    def test_source_mtime_ns_reads_through_the_module_cache(self, monkeypatch):
        """``_source_mtime_ns`` must go through the TTL cache, not stat directly.

        Real failure mode: a refactor that called ``_stat_mtime_ns`` from
        ``_get_image`` again would silently restore the per-request NAS stat.
        Nothing else would go red — the images would still be correct, just
        slower on exactly the setup that cannot afford it.
        """
        clock = _FakeClock()
        stat = _CountingStat(value=777)
        monkeypatch.setattr(
            svc_mod, "_mtime_cache",
            svc_mod._MtimeStatCache(clock=clock, stat_fn=stat),
        )

        assert svc_mod._source_mtime_ns("J:/nas/photo.dng") == 777
        assert svc_mod._source_mtime_ns("J:/nas/photo.dng") == 777
        assert len(stat.calls) == 1

    def test_entries_stay_bounded_across_many_distinct_paths(self):
        """10k distinct paths must not leave 10k entries behind.

        Real failure mode: an entry is useless after its 5 s TTL, but nothing
        revisits it to evict it. Browsing a large library would grow the map
        by one entry per distinct file previewed and never shrink it for the
        life of the process — an unbounded leak that no test would notice,
        because every cache lookup keeps returning the right answer.
        """
        clock = _FakeClock()
        cache = svc_mod._MtimeStatCache(
            clock=clock, stat_fn=_CountingStat(), max_entries=64
        )

        for i in range(10_000):
            cache.get(f"J:/nas/photo_{i}.dng")
            clock.advance(6.0)  # each path is stale before the next arrives

        assert len(cache._entries) <= 64, (
            f"cache grew to {len(cache._entries)} entries with a cap of 64"
        )

    def test_bound_holds_even_when_nothing_has_expired(self):
        """A burst wider than the cap inside ONE TTL still stays bounded.

        The expiry sweep finds nothing to drop here (no time passes), so this
        is the path where oldest-first eviction has to carry the bound on its
        own — the case a sweep-only implementation would leak through.
        """
        clock = _FakeClock()
        cache = svc_mod._MtimeStatCache(
            clock=clock, stat_fn=_CountingStat(), max_entries=32
        )

        for i in range(500):
            cache.get(f"J:/nas/burst_{i}.dng")  # clock never advances

        assert len(cache._entries) <= 32

    def test_eviction_does_not_break_the_burst_saving(self):
        """Bounding must not cost the one-stat-per-burst property.

        Guards the obvious wrong fix — evicting on every insert would make
        each repeat request a miss again, quietly restoring the per-request
        NAS stat this cache exists to remove.
        """
        clock = _FakeClock()
        stat = _CountingStat(value=42)
        cache = svc_mod._MtimeStatCache(clock=clock, stat_fn=stat, max_entries=64)

        for _ in range(10):
            assert cache.get("J:/nas/hot.dng") == 42

        assert len(stat.calls) == 1

    def test_missing_source_still_degrades_to_zero(self, monkeypatch):
        """A stat failure is cached like any other value and stays 0.

        The real stat function is used here (no stub) so this also pins that
        the TTL layer did not change the missing-file contract: a deleted
        source yields a deterministic key rather than raising.
        """
        monkeypatch.setattr(
            svc_mod, "_mtime_cache", svc_mod._MtimeStatCache(clock=_FakeClock())
        )
        assert svc_mod._source_mtime_ns("/definitely/does/not/exist.jpg") == 0


class TestSourceMtimeCacheFreshness:
    """Correction #11: overwriting a source file in place (same path + size)
    must not keep serving the old cached bytes forever.

    Before the fix, ``_compute_cache_key`` was ``sha1(path|size)`` only, so
    an in-place edit (crop/re-export writing to the same path) resolved to
    the SAME disk-cache file and was served/304'd indefinitely. Folding
    source mtime_ns into the key means an edit produces a fresh key.
    """

    def test_compute_cache_key_changes_with_source_mtime_same_path_and_size(self):
        """Same path + size_key, different source_mtime_ns -> different key."""
        key_a = _compute_cache_key("/photos/photo.jpg", 256, source_mtime_ns=1000)
        key_b = _compute_cache_key("/photos/photo.jpg", 256, source_mtime_ns=2000)
        assert key_a != key_b

    def test_compute_cache_key_stable_for_same_inputs(self):
        """Same (path, size, mtime) -> deterministic, reproducible key."""
        key_a = _compute_cache_key("/photos/photo.jpg", 256, source_mtime_ns=1000)
        key_b = _compute_cache_key("/photos/photo.jpg", 256, source_mtime_ns=1000)
        assert key_a == key_b

    def test_get_image_uses_a_fresh_key_after_source_overwritten_in_place(
        self, tmp_path, monkeypatch
    ):
        """End-to-end: _get_image on an overwritten source (same path, same
        size arg) must NOT return the stale disk-cached bytes.

        Real failure mode this pins: a user crops photo.jpg and re-exports
        to the SAME path. Before the fix, _get_image's cache key was
        path+size only, so the old disk-cache entry (or in-mem entry) was
        returned unchanged — the crop was invisible in the UI.

        #622 Phase 2 made the time dimension explicit rather than weakening
        this guarantee: the mtime stat is TTL-cached for 5 s, so the edit
        becomes visible once the TTL lapses (a burst inside the window
        deliberately reuses one stat — see ``TestMtimeStatCacheTTL``). The
        injected clock below is what advances past the TTL; without it this
        test would be asserting the pre-Phase-2 "instantly visible" contract
        that the coordinator work knowingly traded away.
        """
        clock = _FakeClock()
        monkeypatch.setattr(
            svc_mod, "_mtime_cache", svc_mod._MtimeStatCache(clock=clock)
        )
        svc = ImageService.__new__(ImageService)
        svc._versioned_disk_path = tmp_path
        svc._thumb_cache = _ByteBudgetLRUCache(1_000_000)
        svc._preview_cache = _ByteBudgetLRUCache(1_000_000)
        svc._pillow_available = True
        svc._pillow_heif_available = False
        svc._rawpy_available = False

        source = tmp_path / "photo.jpg"
        source.write_bytes(b"original-bytes")

        old_jpeg = _make_jpeg(4, 4)
        new_jpeg = _make_jpeg(8, 8)

        with patch.object(svc, "_load_from_source") as mock_load:
            mock_load.return_value = old_jpeg
            first = svc._get_image(str(source), 128)
        assert first == old_jpeg

        # Simulate an in-place overwrite: same path, new content, later mtime.
        import os
        import time

        time.sleep(0.01)
        source.write_bytes(b"cropped-bytes-same-path")
        os.utime(source, ns=(time.time_ns(), time.time_ns()))
        # Past the 5 s stat TTL — the next request re-stats and sees the edit.
        clock.advance(6.0)

        with patch.object(svc, "_load_from_source") as mock_load:
            mock_load.return_value = new_jpeg
            second = svc._get_image(str(source), 128)

        assert second == new_jpeg, (
            "after an in-place source overwrite, _get_image must decode "
            "fresh bytes instead of returning the stale disk/mem cache entry"
        )

    def test_source_mtime_ns_defaults_to_zero_when_source_missing(self):
        """A stat failure (deleted/moved source) degrades to mtime=0 rather
        than raising — the cache key stays deterministic for a missing file
        instead of crashing the request."""
        assert svc_mod._source_mtime_ns("/definitely/does/not/exist.jpg") == 0


# ── status_reporter wiring (#622 Phase 1) ────────────────────────────────


class TestStatusReporterWiring:
    """The migration-notice plumbing — the app builds ImageService
    BEFORE any status reporter exists, so the legacy-cache wipe
    message has to be queueable for later delivery. These tests pin both
    paths (synchronous reporter present + deferred reporter-attached-later).
    """

    def test_status_reporter_called_when_reporter_is_set_at_migration_time(
        self, tmp_path
    ):
        """Sync path: a reporter set at construction (or before migration runs)
        is called with the rebuilding-cache message when legacy files exist.

        Failure mode: the original code path that omitted the reporter call
        for the migration notice would leave the user staring at a slower-than-
        normal first launch with no idea that the cache is rebuilding.
        """
        legacy = tmp_path / f"{'c' * 40}.jpg"
        legacy.write_bytes(b"legacy-thumb")

        reporter = MagicMock()
        svc = ImageService.__new__(ImageService)
        svc._status_reporter = reporter
        svc._pending_status_msg = None
        svc._disk_path = tmp_path

        svc._migrate_legacy_disk_cache()

        reporter.assert_called_once()
        msg_arg = reporter.call_args.args[0]
        assert "cache" in msg_arg.lower(), (
            f"Reporter call must include 'cache' in the message, got: {msg_arg!r}"
        )
        assert svc._pending_status_msg is None, (
            "Pending msg must not be set when reporter consumed it synchronously"
        )

    def test_pending_message_queued_when_no_reporter_at_migration_time(
        self, tmp_path
    ):
        """Deferred path: when reporter is None at migration time, the message
        is queued onto ``_pending_status_msg`` so ``set_status_reporter`` can
        flush it later.

        Failure mode: without the queue, the pre-reporter ImageService
        construction silently drops the notice — the user sees no status
        indication of the one-time rebuild.
        """
        legacy = tmp_path / f"{'c' * 40}.jpg"
        legacy.write_bytes(b"legacy-thumb")

        svc = ImageService.__new__(ImageService)
        svc._status_reporter = None
        svc._pending_status_msg = None
        svc._disk_path = tmp_path

        svc._migrate_legacy_disk_cache()

        assert svc._pending_status_msg is not None, (
            "Migration must queue a pending message when reporter is None"
        )
        assert "cache" in svc._pending_status_msg.lower()

    def test_set_status_reporter_flushes_pending_message(self, tmp_path):
        """``set_status_reporter`` synchronously delivers any queued message.

        Failure mode: a setter that overrode the reporter but failed to
        flush the queue would leave the user without the notice for the
        rest of the session (the migration only fires once).
        """
        svc = ImageService.__new__(ImageService)
        svc._status_reporter = None
        svc._pending_status_msg = "Rebuilding thumbnail cache (version 1)…"

        reporter = MagicMock()
        svc.set_status_reporter(reporter)

        reporter.assert_called_once_with("Rebuilding thumbnail cache (version 1)…")
        assert svc._pending_status_msg is None, (
            "Pending msg must be cleared after flush so a second "
            "set_status_reporter call doesn't re-deliver it"
        )

    def test_set_status_reporter_no_pending_no_call(self, tmp_path):
        """``set_status_reporter`` without a queued message does NOT call the
        reporter — first-install or already-migrated launches must stay quiet.

        Failure mode: an unconditional call would spam the status bar with
        an empty message on every fresh-install launch (no legacy thumbs to
        wipe → no pending msg → reporter should not be called).
        """
        svc = ImageService.__new__(ImageService)
        svc._status_reporter = None
        svc._pending_status_msg = None

        reporter = MagicMock()
        svc.set_status_reporter(reporter)

        reporter.assert_not_called()
        assert svc._status_reporter is reporter, (
            "Reporter must still be attached even when no pending msg existed"
        )

    def test_set_status_reporter_swallows_reporter_exception(self, tmp_path):
        """A reporter that raises during flush must not propagate.

        Failure mode: a fragile status-bar implementation that raises on a
        message containing certain characters could bring down the whole
        app construction path. The setter's try/except keeps the
        startup robust.
        """
        svc = ImageService.__new__(ImageService)
        svc._status_reporter = None
        svc._pending_status_msg = "ignored"

        def boom(_msg):
            raise RuntimeError("status bar exploded")

        svc.set_status_reporter(boom)  # must not raise
        assert svc._pending_status_msg is None, (
            "Pending msg cleared even on reporter exception "
            "(prevents repeated retries)"
        )

    def test_build_rebuilding_cache_message_uses_translator_when_available(
        self, tmp_path
    ):
        """When ``infrastructure.i18n.t`` resolves the key, the translated
        string wins. Confirms the i18n path is wired.

        Failure mode: a regression where ``_build_rebuilding_cache_message``
        ignored the translator would leave Chinese users seeing English on
        a translated cache-rebuild flow.
        """
        svc = ImageService.__new__(ImageService)
        with patch(
            "infrastructure.i18n.t",
            return_value="TRANSLATED-CACHE-MSG",
        ):
            msg = svc._build_rebuilding_cache_message()
        assert msg == "TRANSLATED-CACHE-MSG"

    def test_build_rebuilding_cache_message_falls_back_on_catalog_miss(
        self, tmp_path
    ):
        """When the translator returns the bare key (catalog miss), the
        fallback English string is returned instead.

        Failure mode: an English-locale user seeing the literal dotted key
        "preview.rebuilding_cache" in the status bar instead of a sentence —
        the canonical translator-miss UX bug class.
        """
        svc = ImageService.__new__(ImageService)
        with patch(
            "infrastructure.i18n.t",
            return_value="preview.rebuilding_cache",
        ):
            msg = svc._build_rebuilding_cache_message()
        assert "Rebuilding thumbnail cache" in msg
        assert PREVIEW_RECIPE_VERSION in msg


# ── Windows' own previews ────────────────────────────────────────────────


def test_windows_is_never_asked_for_an_icon():
    """Catches: every video shows the same icon of its file type (28 of 28 did). COM cannot
    run here, so this looks at the flags; what they do is in the Windows documentation."""
    assert _SHELL_GETIMAGE_FLAG_ATTEMPTS
    assert all(flags & _SIIGBF_THUMBNAILONLY for flags in _SHELL_GETIMAGE_FLAG_ATTEMPTS)


# ── Whose picture comes first ────────────────────────────────────────────


def _wait_until(is_so) -> None:
    end = time.monotonic() + 10
    while not is_so():
        assert time.monotonic() < end
        time.sleep(0.001)


def test_the_opened_photo_is_decoded_next_and_then_the_newest_small_one():
    """Catches: the photo that a person opens comes only after a page of others."""
    turns, order, first_may_end = svc_mod._Turns(room=8), [], threading.Event()

    def decode(name: str, is_large: bool) -> None:
        with turns.turn(is_large=is_large, threads=4):
            order.append(name)
            if name == "first":
                assert first_may_end.wait(10)

    names = [("first", True), ("old", False), ("opened", True), ("read ahead", True), ("new", False)]
    threads = [threading.Thread(target=decode, args=one) for one in names]
    for at, thread in enumerate(threads):
        thread.start()
        _wait_until(lambda started=at + 1: len(order) + len(turns._waiting) == started)
    assert order == ["first"]
    first_may_end.set()
    for thread in threads:
        thread.join(10)
    assert order == ["first", "opened", "read ahead", "new", "old"]


def test_photos_that_leave_room_for_one_another_are_decoded_together():
    turns = svc_mod._Turns(room=2)
    together = threading.Barrier(2, timeout=10)

    def decode() -> None:
        with turns.turn(is_large=False, threads=1):
            together.wait()

    threads = [threading.Thread(target=decode) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not together.broken


def test_the_opened_photo_does_not_wait_for_a_small_one():
    turns = svc_mod._Turns(room=4)
    with turns.turn(is_large=False, threads=4):
        opened = threading.Thread(target=lambda: turns.turn(is_large=True, threads=4).__enter__())
        opened.start()
        opened.join(10)
        assert not opened.is_alive()


def test_a_photo_nobody_waits_for_is_not_decoded_and_not_remembered_as_broken(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path / "data"))
    photo = tmp_path / "a.heic"
    PILImage.new("RGB", (300, 200), (200, 30, 30)).save(photo)
    svc = ImageService()
    with pytest.raises(svc_mod.NoLongerWanted):
        svc.get_image_bytes(str(photo), 0, is_wanted=lambda: False)
    with PILImage.open(io.BytesIO(svc.get_image_bytes(str(photo), 0))) as shown:
        assert shown.size == (300, 200)


# ── Pictures of videos ───────────────────────────────────────────────────


@pytest.fixture
def clip(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(ImageService, "_load_via_shell_thumbnail", lambda *_: None)
    path = tmp_path / "clip.mov"
    path.write_bytes(b"a video")
    return str(path)


def test_the_picture_of_a_video_takes_the_place_of_the_stored_icon(clip):
    """Catches: the icon that an earlier version stored is shown for ever."""
    frame, asked = _make_jpeg(40, 30), []
    svc = ImageService(first_frame=lambda path, side, is_wanted: asked.append(side) or frame)
    icon = svc._versioned_disk_path / f"{_compute_cache_key(clip, 512, 5)}.jpg"
    icon.write_bytes(_make_jpeg(9, 9))
    assert svc.get_image_bytes(clip, 512, source_mtime_ns=5) == frame
    assert not icon.exists()
    assert svc.image_disk_cache_path(clip, 512, 5).read_bytes() == frame
    assert svc.get_image_bytes(clip, 512, source_mtime_ns=5) == frame
    assert asked == [512]


def test_a_video_without_a_picture_gets_no_other_one(clip):
    """Catches: a grey square is stored as if it were a picture of the video."""
    asked = []
    svc = ImageService(first_frame=lambda path, side, is_wanted: asked.append(side))
    assert svc.get_image_bytes(clip, 512) == b""
    assert svc.get_image_bytes(clip, 512) == b""
    assert asked == [512], "it is asked once: that can take a second"
    assert list(svc._versioned_disk_path.iterdir()) == []


def test_a_video_that_could_not_be_read_is_asked_again_after_a_minute(clip, monkeypatch):
    """Catches: a drive that was waking up leaves a video without its picture until a restart."""
    now, frames = [1000.0], [None, _make_jpeg(40, 30)]
    monkeypatch.setattr(svc_mod.time, "monotonic", lambda: now[0])
    svc = ImageService(first_frame=lambda path, side, is_wanted: frames.pop(0))
    assert svc.get_image_bytes(clip, 512) == b""
    now[0] += 30
    assert svc.get_image_bytes(clip, 512) == b""
    now[0] += 31
    assert svc.get_image_bytes(clip, 512) != b""


def test_windows_is_not_asked_for_a_video_that_left_the_page(clip, monkeypatch):
    monkeypatch.setattr(ImageService, "_load_via_shell_thumbnail", lambda *_: pytest.fail("Windows was asked"))
    svc = ImageService(first_frame=lambda path, side, is_wanted: None)
    with pytest.raises(svc_mod.NoLongerWanted):
        svc.get_image_bytes(clip, 512, is_wanted=lambda: False)


def test_an_icon_that_is_in_use_does_not_cost_the_picture(clip, monkeypatch):
    """Windows refuses to delete a file that another request is reading."""
    svc = ImageService(first_frame=lambda path, side, is_wanted: _make_jpeg(40, 30))
    monkeypatch.setattr(Path, "unlink", MagicMock(side_effect=PermissionError("in use")))
    assert svc.get_image_bytes(clip, 512, source_mtime_ns=5) == _make_jpeg(40, 30)


def test_windows_is_asked_once_when_it_says_that_a_video_has_no_picture():
    """Catches: 0.9 seconds for each such video instead of 0.2, for four times the same no."""
    refused, unknown = -0x7FFB4E00, -0x7FFFBFFB  # as COM gives them: 0x8004B200, 0x80004005
    asked = []

    def windows(answers):
        asked.clear()
        return lambda px, flags: asked.append((px, flags)) or answers.pop(0)

    assert list(svc_mod._bitmaps(windows([(refused, None)]), [512, 1024])) == []
    assert len(asked) == 1
    assert list(svc_mod._bitmaps(windows([(unknown, None), (0, "small"), (0, "large")]), [512, 1024])) == ["small", "large"]
    assert [px for px, _ in asked] == [512, 512, 1024]
