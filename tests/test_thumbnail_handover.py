"""The scan's thumbnails reach the picture cache of the review screen."""
from __future__ import annotations

import io
import os
import sqlite3
import threading
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.web.routes.image import router as image_router
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.scan_runner import run_pipeline
from core.app_service.thumbnail_handover import hand_over_thumbnails
from infrastructure.image_service import ImageService
from scanner.dedup import HashResult, ManifestRow
from scanner.hasher import read_for_record, run_hash_for_record
from scanner.thumb_store import ThumbBytes
from scanner.thumbnail import SCAN_ONLY, thumbnail_from_image
from scanner.walker import FileRecord


class _Bus:
    """Collects log lines; every other event is ignored."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, msg: str) -> None:
        self.lines.append(msg)

    def __getattr__(self, _name):
        return lambda *_a, **_k: None


def _photo(path: Path, seed: int, quality: int = 92, size=(1600, 1200)) -> Path:
    cells = np.random.default_rng(seed).integers(0, 256, (9, 12, 3), dtype=np.uint8)
    image = Image.fromarray(cells).resize(size, Image.Resampling.BICUBIC)
    image.save(path, quality=quality)
    return path


def _scan(folder: Path, service: ImageService, token=None) -> list[tuple[str, str | None]]:
    out = folder.parent / "m.sqlite"
    config = ScanConfig(sources={"s": folder}, output_path=out, workers=2)
    run_pipeline(config, token or _CancelToken(), _Bus(), service.thumbnail_keeper())
    with sqlite3.connect(out) as conn:
        return conn.execute("SELECT source_path, group_id FROM migration_manifest").fetchall()


def _client(service: ImageService, root: Path) -> TestClient:
    app = FastAPI()
    app.include_router(image_router)
    app.state.image_service = service
    app.state.allowed_roots = [root]
    return TestClient(app)


@pytest.fixture(name="service")
def _service(tmp_path) -> ImageService:
    return ImageService({"thumbnail_disk_cache_dir": str(tmp_path / "cache")})


@pytest.fixture(name="library")
def _library(tmp_path) -> Path:
    folder = tmp_path / "Library"
    folder.mkdir()
    _photo(folder / "a.jpg", 1)
    _photo(folder / "a_copy.jpg", 1, quality=80)
    _photo(folder / "alone.jpg", 2)
    return folder


def _cached(service: ImageService) -> list[Path]:
    return sorted(Path(service._disk_dir).rglob("*.*"))


class TestScanToReview:
    def test_the_review_shows_grouped_pictures_without_decoding_them(
        self, library, service, monkeypatch
    ):
        rows = _scan(library, service)
        grouped = [path for path, group in rows if group]
        assert sorted(Path(p).name for p in grouped) == ["a.jpg", "a_copy.jpg"]
        assert len(_cached(service)) == 2, "one file per grouped picture, none for the lone one"

        monkeypatch.setattr(
            service, "_load_from_source", lambda *_: pytest.fail("the review decoded the file")
        )
        client = _client(service, library)
        for path in grouped:
            answer = client.get("/api/image", params={"path": path, "size": 512})
            assert answer.status_code == 200
            with Image.open(io.BytesIO(answer.content)) as shown:
                assert shown.size == (512, 384)

    def test_a_picture_edited_after_the_scan_is_decoded_again(self, library, service):
        _scan(library, service)
        edited = library / "a.jpg"
        before = edited.stat().st_mtime_ns
        _photo(edited, 7, size=(1200, 1200))
        os.utime(edited, ns=(before + 10**9, before + 10**9))

        answer = _client(service, library).get("/api/image", params={"path": str(edited), "size": 512})

        with Image.open(io.BytesIO(answer.content)) as shown:
            assert shown.size == (512, 512), "the review still shows the picture from before the edit"

    def test_a_second_scan_leaves_the_cache_as_it_is(self, library, service):
        _scan(library, service)
        first = {p: p.stat().st_mtime_ns for p in _cached(service)}
        _scan(library, service)
        assert {p: p.stat().st_mtime_ns for p in _cached(service)} == first

    def test_the_cache_is_listed_once_for_all_pictures(self, library, service, monkeypatch):
        """Once for each picture takes minutes in a library of thousands."""
        listed, real = [], os.scandir

        def scandir(folder):
            listed.append(Path(folder))
            return real(folder)

        monkeypatch.setattr("infrastructure.image_service.os.scandir", scandir)
        _scan(library, service)
        assert listed.count(service._versioned_disk_path) == 1
        assert len(_cached(service)) == 2, "one picture or none: nothing is tested"

    def test_a_scan_counts_as_a_use_of_the_pictures(self, library, service):
        """Catches: a library that is scanned but rarely reviewed loses its pictures."""
        _scan(library, service)
        for picture in _cached(service):
            os.utime(picture, (1e9, 1e9))
        _scan(library, service)
        assert all(picture.stat().st_mtime > 1.7e9 for picture in _cached(service))

    @pytest.mark.parametrize("suffix, options", [
        ("jpg", {"quality": 90}), ("png", {}), ("webp", {"quality": 90}), ("heic", {"quality": 80}),
    ])
    def test_the_scan_and_the_review_make_the_same_thumbnail(self, tmp_path, service, suffix, options):
        """One recipe: a picture must not change its look depending on
        whether the scan or the review made its thumbnail."""
        if suffix == "heic":
            pytest.importorskip("pillow_heif").register_heif_opener()
        path = tmp_path / f"p.{suffix}"
        with Image.open(_photo(tmp_path / "src.jpg", 3)) as image:
            exif = Image.Exif()
            exif[0x0112] = 6
            image.save(path, exif=exif, **options)
        kind = "jpeg" if suffix == "jpg" else suffix
        _, hashed = run_hash_for_record(0, FileRecord(path, "s", kind))

        assert service.get_image_bytes(str(path), 512) == hashed.thumb.bytes()


    @pytest.mark.parametrize("suffix, options", [("png", {}), ("webp", {"lossless": True, "exact": True})])
    def test_a_shape_held_only_by_the_transparency_stays_visible(
        self, tmp_path, service, suffix, options
    ):
        """A white logo on transparent ground: with the alpha dropped before
        the resize, every such logo is the same blank white tile."""
        path = tmp_path / f"logo.{suffix}"
        alpha = Image.new("L", (1600, 1200), 0)
        alpha.paste(255, (400, 300, 1200, 900))
        logo = Image.new("RGB", (1600, 1200), "white")
        logo.putalpha(alpha)
        logo.save(path, **options)

        shown = service.get_image_bytes(str(path), 512)
        _, hashed = run_hash_for_record(0, FileRecord(path, "s", suffix))

        with Image.open(io.BytesIO(shown)) as image:
            low, high = image.convert("L").getextrema()
        assert low < 20 and high > 235
        assert hashed.thumb.bytes() == shown


def _row_and_hash(path: Path, thumb_side: int, source_side: int, mtime_ns: int | None = 5):
    buf = io.BytesIO()
    Image.new("RGB", (thumb_side, thumb_side // 2)).save(buf, "JPEG")
    record = FileRecord(path, "s", "raw", mtime_ns=mtime_ns)
    hashed = HashResult(
        record=record, sha256="x", phash=None, exif_date=None,
        pixel_width=source_side, pixel_height=source_side // 2, thumb=ThumbBytes(buf.getvalue()),
    )
    row = ManifestRow(source_path=str(path), source_label="s", action="", source_hash="x",
                      phash=None, hamming_distance=None, duplicate_of=None, group_id="g", reason="")
    return row, hashed


def _keeps_what_it_gets(_path, _mtime_ns, picture) -> bool:
    return picture() is not None


class TestWhatIsHandedOver:
    @pytest.mark.parametrize("thumb_side, source_side, expected", [
        (160, 8064, 0),   # a RAW with a small embedded preview: the review decodes it in full
        (504, 4032, 1),   # one libjpeg step under the cap
        (300, 300, 1),    # a small picture is never enlarged
    ])
    def test_only_a_thumbnail_as_large_as_the_review_makes(
        self, tmp_path, thumb_side, source_side, expected
    ):
        row, hashed = _row_and_hash(tmp_path / "x.dng", thumb_side, source_side)
        assert hand_over_thumbnails([row], [hashed], _keeps_what_it_gets) == (expected, 0)

    def test_a_raw_the_scan_developed_itself_is_left_to_the_review(self, tmp_path):
        row, hashed = _row_and_hash(tmp_path / "x.dng", 512, 4000)
        with Image.open(io.BytesIO(hashed.thumb.bytes())) as image:
            hashed.thumb = ThumbBytes(thumbnail_from_image(image, comment=SCAN_ONLY))
        assert hand_over_thumbnails([row], [hashed], _keeps_what_it_gets) == (0, 0)

    def test_folders_that_differ_only_in_case_stay_apart(self, tmp_path, monkeypatch):
        """A NAS can hold ``Trip`` and ``trip``; one shared cache name would
        show one photo in the place of the other."""
        monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self)
        pairs = [_row_and_hash(tmp_path / name / "a.jpg", 512, 4000) for name in ("Trip", "trip")]
        kept = []
        hand_over_thumbnails(
            [r for r, _ in pairs], [h for _, h in pairs], lambda p, *_: bool(kept.append(p)) or True
        )
        assert [Path(p).parent.name for p in kept] == ["Trip", "trip"]

    def test_the_drive_is_asked_for_many_folders_at_a_time(self, tmp_path, monkeypatch):
        """One after the other, a network drive takes seconds for a large library."""
        both = threading.Barrier(2, timeout=10)
        monkeypatch.setattr(Path, "resolve", lambda self, strict=False: (both.wait(), self)[1])
        pairs = [_row_and_hash(tmp_path / name / "a.jpg", 512, 4000) for name in ("one", "two")]
        assert hand_over_thumbnails([r for r, _ in pairs], [h for _, h in pairs], _keeps_what_it_gets) == (2, 0)

    def test_a_folder_that_does_not_answer_is_counted(self, tmp_path, monkeypatch):
        def resolve(self, strict=False):
            if self.name == "gone":
                raise OSError(53, "The network path was not found")
            return self

        monkeypatch.setattr(Path, "resolve", resolve)
        pairs = [_row_and_hash(tmp_path / name / "a.jpg", 512, 4000) for name in ("gone", "here")]
        assert hand_over_thumbnails([r for r, _ in pairs], [h for _, h in pairs], _keeps_what_it_gets) == (1, 1)

    def test_a_full_disk_is_counted_and_does_not_stop_the_scan(self, tmp_path):
        pairs = [_row_and_hash(tmp_path / f"{i}.dng", 512, 4000) for i in range(3)]
        calls = []

        def keep(path, _mtime, _jpeg):
            calls.append(path)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return True

        assert hand_over_thumbnails([r for r, _ in pairs], [h for _, h in pairs], keep) == (2, 1)

    def test_cancel_stops_it(self, tmp_path):
        row, hashed = _row_and_hash(tmp_path / "x.dng", 512, 4000)
        assert hand_over_thumbnails([row], [hashed], lambda *_: True, lambda: True) == (0, 0)


def test_the_stored_time_belongs_to_the_bytes_that_were_read(tmp_path):
    """A file replaced after it was read must not lend its new time to the old
    picture: the review would show the old one for as long as the cache lives."""
    path = _photo(tmp_path / "a.jpg", 1)
    os.utime(path, ns=(10**18, 10**18))

    _, record, data = read_for_record(0, FileRecord(path, "s", "jpeg"))
    _photo(path, 2)

    assert record.mtime_ns == 10**18
    assert data != path.read_bytes()
