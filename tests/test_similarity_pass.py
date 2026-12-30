"""Tests for core/app_service/similarity_pass.apply_similarity_to_rows.

The pass stores, per grouped row, how alike it looks to its group's Ref. Each
test names what a user would lose if it failed: a wrong number on the review
screen, a number on the Ref itself, or a number claimed for a picture that
was never measured.
"""

from __future__ import annotations

import sqlite3
import weakref
from contextlib import closing
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance

from core.app_service.review_service import group_by, load_review
from core.app_service.similarity_pass import apply_similarity_to_rows
from infrastructure.list_settings import LOOK_ALIKES, LOOK_ALIKES_AND_BURSTS
from scanner.dedup import HashResult, ManifestRow
from scanner.manifest import write_manifest
from scanner.similarity import Signature
from scanner.thumb_store import ThumbBytes
from scanner.thumbnail import thumbnail_from_image
from scanner.walker import FileRecord


def _scene(seed: int, size: tuple[int, int] = (640, 480)) -> Image.Image:
    """A textured colour picture with hard-edged blocks."""
    rng = np.random.default_rng(seed)
    base = Image.fromarray(rng.integers(0, 256, (6, 8, 3), dtype=np.uint8)).resize(size, Image.BICUBIC)
    texture = Image.fromarray(rng.integers(0, 256, (60, 80), dtype=np.uint8)).resize(size, Image.BILINEAR)
    im = Image.blend(base, Image.merge("RGB", [texture] * 3), 0.35)
    draw = ImageDraw.Draw(im)
    for _ in range(12 if min(size) > 130 else 0):
        x, y = int(rng.integers(0, size[0] - 60)), int(rng.integers(0, size[1] - 60))
        w, h = int(rng.integers(20, 120)), int(rng.integers(20, 120))
        draw.rectangle([x, y, x + w, y + h], fill=tuple(int(v) for v in rng.integers(0, 256, 3)))
    return im


def _darker(picture: Image.Image) -> Image.Image:
    return ImageEnhance.Brightness(picture).enhance(0.5)


def _thumb(picture: Image.Image) -> ThumbBytes:
    return ThumbBytes(thumbnail_from_image(picture.copy()))


def _hashed(path: str, sha: str, thumb: ThumbBytes | None) -> HashResult:
    return HashResult(
        record=FileRecord(path=Path(path), source_label="src", file_type="jpeg"),
        sha256=sha,
        phash=None,
        exif_date=None,
        thumb=thumb,
    )


def _row(
    path: str,
    action: str,
    sha: str,
    group_id: str | None = "/g/1",
    score: float | None = None,
) -> ManifestRow:
    return ManifestRow(
        # The scan writes str(record.path); the pass keys hash results the same way.
        source_path=str(Path(path)),
        source_label="src",
        action=action,
        source_hash=sha,
        phash=None,
        hamming_distance=None,
        duplicate_of=None,
        reason="",
        group_id=group_id,
        score=score,
    )


class TestMeasuredGroup:
    def test_ref_and_same_bytes_are_100_darker_copy_is_measured(self):
        """The group's Ref carries 100, a byte-identical copy reads 100,
        a visibly different copy reads a real percentage strictly between 30
        and 99, a video and an ungrouped picture stay blank, and the count of
        measured rows is returned."""
        ref_pic = _scene(1)
        ref = _row("/p/ref.jpg", "", "ref", score=0.9)
        dark = _row("/p/dark.jpg", "REVIEW_DUPLICATE", "dark", score=0.5)
        same = _row("/p/same.jpg", "EXACT", "ref", score=0.3)
        video = _row("/p/clip.mov", "REVIEW_DUPLICATE", "vid", score=0.2)
        lone = _row("/p/lone.jpg", "", "lone", group_id=None, score=0.8)
        hashes = [
            _hashed("/p/ref.jpg", "ref", _thumb(ref_pic)),
            _hashed("/p/dark.jpg", "dark", _thumb(_darker(ref_pic))),
            _hashed("/p/same.jpg", "ref", _thumb(ref_pic)),
            _hashed("/p/clip.mov", "vid", None),
            _hashed("/p/lone.jpg", "lone", _thumb(ref_pic)),
        ]
        rows = [ref, dark, same, video, lone]

        measured = apply_similarity_to_rows(rows, hashes)

        assert ref.similarity == 100
        assert same.similarity == 100
        assert isinstance(dark.similarity, int)
        assert 30 < dark.similarity < 99
        assert video.similarity is None
        assert lone.similarity is None
        assert measured == 2

    def test_pixel_identical_copy_with_other_bytes_is_99_never_100(self):
        """Only the same bytes earn 100. A re-saved copy whose pixels match but
        whose file hash differs must show 99: 100 would claim byte identity
        the user has not got."""
        pic = _scene(2)
        ref = _row("/p/ref.jpg", "", "ref", score=0.9)
        copy = _row("/p/copy.jpg", "REVIEW_DUPLICATE", "copy", score=0.5)
        hashes = [
            _hashed("/p/ref.jpg", "ref", _thumb(pic)),
            _hashed("/p/copy.jpg", "copy", _thumb(pic)),
        ]

        apply_similarity_to_rows([ref, copy], hashes)

        assert copy.similarity == 99

    def test_the_ref_is_the_row_pick_ref_winner_picks(self):
        """With two Ref-tier rows (undecided and KEEP) the one with the higher
        score is the Ref the review screen shows. It must carry the Ref's 100;
        the other must carry a number measured against it."""
        pic = _scene(3)
        other = _darker(pic)
        low = _row("/p/low.jpg", "", "low", score=0.4)
        high = _row("/p/high.jpg", "KEEP", "high", score=0.9)
        hashes = [
            _hashed("/p/low.jpg", "low", _thumb(other)),
            _hashed("/p/high.jpg", "high", _thumb(pic)),
        ]

        apply_similarity_to_rows([low, high], hashes)

        assert high.similarity == 100
        assert isinstance(low.similarity, int)
        assert 0 <= low.similarity < 100

    def test_group_whose_ref_has_no_thumbnail_measures_nobody(self):
        """A Ref with no picture to compare against gives no number to anyone
        in its group. A number then would compare against nothing."""
        pic = _scene(4)
        ref = _row("/p/ref.jpg", "", "ref", score=0.9)
        dark = _row("/p/dark.jpg", "REVIEW_DUPLICATE", "dark", score=0.5)
        hashes = [
            _hashed("/p/ref.jpg", "ref", None),
            _hashed("/p/dark.jpg", "dark", _thumb(_darker(pic))),
        ]

        measured = apply_similarity_to_rows([ref, dark], hashes)

        assert ref.similarity is None
        assert dark.similarity is None
        assert measured == 0

    def test_cancelled_scan_measures_nothing(self):
        """A cancel during the scan must stop the measuring step: nothing gets
        a number and the count is zero."""
        pic = _scene(5)
        ref = _row("/p/ref.jpg", "", "ref", score=0.9)
        dark = _row("/p/dark.jpg", "REVIEW_DUPLICATE", "dark", score=0.5)
        hashes = [
            _hashed("/p/ref.jpg", "ref", _thumb(pic)),
            _hashed("/p/dark.jpg", "dark", _thumb(_darker(pic))),
        ]

        measured = apply_similarity_to_rows([ref, dark], hashes, cancelled=lambda: True)

        assert dark.similarity is None
        assert measured == 0


class TestBothWaysOfGrouping:
    """A burst of two pictures, each with a darker copy."""

    def _burst(self) -> tuple[list[ManifestRow], list[HashResult]]:
        rows, hashes = [], []
        for name, seed, score in (("a", 6, 0.9), ("b", 7, 0.6)):
            picture = _scene(seed)
            for copy, action, thumb in (
                (name, "", _thumb(picture)),
                (f"{name}_dark", "REVIEW_DUPLICATE", _thumb(_darker(picture))),
            ):
                path = f"/p/{copy}.jpg"
                row = _row(path, action, copy, score=score)
                row.content_group_id = f"/p/{name}.jpg"
                rows.append(row)
                hashes.append(_hashed(path, copy, thumb))
                score -= 0.1
        return rows, hashes

    @staticmethod
    def _shown(manifest: Path, way: str) -> dict[str, dict]:
        load_review(str(manifest))  # brings the file to the current schema
        # A window shows the short answer to a change, and a new one reads the list.
        short, whole = (
            {row["basename"]: row["similarity"] for group in answer["groups"] for row in group["items"]}
            for answer in (group_by(str(manifest), way), load_review(str(manifest)))
        )
        assert short == whole
        return whole

    def test_each_group_shows_how_alike_its_own_files_look(self, tmp_path):
        """The files of a part once had a number against a Ref that is in another
        group, so the whole part showed dashes."""
        rows, hashes = self._burst()
        assert apply_similarity_to_rows(rows, hashes) == 3
        manifest = tmp_path / "list.sqlite"
        write_manifest(rows, manifest)

        wide = self._shown(manifest, LOOK_ALIKES_AND_BURSTS)
        strict = self._shown(manifest, LOOK_ALIKES)
        assert wide["a.jpg"]["kind"] == strict["a.jpg"]["kind"] == "ref"
        assert wide["a_dark.jpg"] == strict["a_dark.jpg"]
        assert wide["b.jpg"]["kind"] == "passenger"
        assert strict["b.jpg"] == {"kind": "ref", "percent": None}
        assert strict["b_dark.jpg"]["kind"] == "percent"
        assert wide["b_dark.jpg"]["percent"] < strict["b_dark.jpg"]["percent"] < 99

    def test_a_list_of_an_older_version_shows_a_dash_and_no_wrong_number(self, tmp_path):
        rows, hashes = self._burst()
        apply_similarity_to_rows(rows, hashes)
        manifest = tmp_path / "list.sqlite"
        write_manifest(rows, manifest)
        with closing(sqlite3.connect(manifest)) as db:
            db.execute("ALTER TABLE migration_manifest DROP COLUMN look_alike_similarity")
            db.commit()

        strict = self._shown(manifest, LOOK_ALIKES)
        assert strict["b_dark.jpg"] == {"kind": "none", "percent": None}
        assert strict["a_dark.jpg"]["kind"] == "percent"

    def test_a_part_that_is_alone_in_its_group_by_now_keeps_its_numbers(self, tmp_path):
        """The short answer once left it out, as a group that is the same in both ways, and
        the window went on to show the dash of the wide way."""
        rows, hashes = self._burst()
        apply_similarity_to_rows(rows, hashes)
        manifest = tmp_path / "list.sqlite"
        write_manifest(rows, manifest)
        load_review(str(manifest))  # brings the file to the current schema
        with closing(sqlite3.connect(manifest)) as db:
            db.execute(
                "UPDATE migration_manifest SET outcome = 'deleted' WHERE content_group_id = '/p/a.jpg'"
            )
            db.commit()

        assert self._shown(manifest, LOOK_ALIKES)["b_dark.jpg"]["kind"] == "percent"
        # Its Ref is another one than the numbers of the wide way are against.
        assert self._shown(manifest, LOOK_ALIKES_AND_BURSTS)["b_dark.jpg"]["percent"] is None

    def test_a_long_burst_needs_no_more_memory_than_a_short_one(self, monkeypatch):
        """Every signature of a group was once kept: 2 MB for each photo of a burst."""
        alive: weakref.WeakSet[Signature] = weakref.WeakSet()
        most = 0
        original = Signature.from_image.__func__

        def counted(cls, image):
            nonlocal most
            signature = original(cls, image)
            alive.add(signature)
            most = max(most, len(alive))
            return signature

        monkeypatch.setattr(Signature, "from_image", classmethod(counted))
        rows, hashes = [], []
        for number in range(12):
            path = f"/p/{number}.jpg"
            row = _row(path, "", str(number), score=1 - number / 100)
            row.content_group_id = f"part {number // 4}"
            rows.append(row)
            hashes.append(_hashed(path, str(number), _thumb(_scene(number))))
        assert apply_similarity_to_rows(rows, hashes) == 11
        # The Ref of the burst, the Ref of the part, the file itself, and one going away.
        assert most <= 4

    def test_a_part_whose_ref_was_not_measured_shows_a_dash(self, tmp_path):
        """The other files of the part have a number against the Ref of the whole
        group, which must not be shown as one against this Ref."""
        rows, hashes = self._burst()
        hashes[2] = _hashed("/p/b.jpg", "b", None)
        apply_similarity_to_rows(rows, hashes)
        manifest = tmp_path / "list.sqlite"
        write_manifest(rows, manifest)

        assert self._shown(manifest, LOOK_ALIKES)["b_dark.jpg"] == {"kind": "none", "percent": None}
