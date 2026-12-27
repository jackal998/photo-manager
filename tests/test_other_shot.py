"""GROUPING_STRATEGY_VERSION "23" — another shot is similar, not exact.

Two shots of one scene can look equal on the small grey pictures. The part of the
capture time below a second tells them apart; nothing else in a date does, because
services and tools rewrite dates.
"""
from __future__ import annotations

import contextlib
import random
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.scan_runner import run_pipeline
from core.services.auto_select import SAVED_AGAIN_REASON, call_other_shots_similar
from qa.web._lookalikes import _portrait
from scanner.dedup import HashResult, ManifestRow
from scanner.other_shot import is_other_shot
from scanner.walker import FileRecord
from tests.keep_best import keep_best
from tests.test_scan_runner import _SpyBus

T0 = datetime(2024, 6, 12, 20, 38, 0)
_SCENE = _portrait((112, 112, 112)).convert("L").resize((600, 450))


def _photo(path: Path, grain: int, seconds: float | None = 0, subsec: str | None = "808",
           camera: str | None = "Phone 1", quality: int = 95) -> None:
    """One scene. ``grain`` is the noise of one press of the shutter."""
    width, height = _SCENE.size
    noise = Image.frombytes("L", _SCENE.size, random.Random(grain).randbytes(width * height))
    picture = ImageChops.add(_SCENE, noise.point(lambda v: v * 5 // 256), offset=-2)
    exif = Image.Exif()
    if camera:
        exif[0x010F], exif[0x0110] = "Maker", camera
    details = {}
    if seconds is not None:
        details[0x9003] = (T0 + timedelta(seconds=seconds)).strftime("%Y:%m:%d %H:%M:%S")
    if subsec is not None:
        details[0x9291] = subsec
    exif[0x8769] = details
    picture.convert("RGB").save(path, "JPEG", quality=quality, exif=exif.tobytes())


def _scan(tmp_path: Path, **options) -> dict[str, dict]:
    out = tmp_path / "manifest.sqlite"
    run_pipeline(
        ScanConfig(sources={"src": tmp_path}, output_path=out, auto_select_enabled=True,
                   auto_select_aggressive_delete=True, **options),
        _CancelToken(), _SpyBus(),
    )
    return _rows(out)


def _rows(manifest: Path) -> dict[str, dict]:
    with contextlib.closing(sqlite3.connect(manifest)) as db:
        db.row_factory = sqlite3.Row
        return {Path(r["source_path"]).name: dict(r) for r in db.execute("SELECT * FROM migration_manifest")}


@pytest.mark.parametrize("second", [
    {"seconds": 3, "subsec": "294"},
    {"seconds": 0, "subsec": "288"},
    {"seconds": 2 * 3600, "subsec": "294"},
], ids=["seconds later", "a burst in one second", "in another time zone"])
@pytest.mark.parametrize("mode", ["camera_run", "content"])
def test_another_shot_is_similar_and_never_marked(tmp_path, second, mode):
    _photo(tmp_path / "a.jpg", 1)
    _photo(tmp_path / "b.jpg", 2, **second)
    rows = _scan(tmp_path, burst_grouping=mode)
    assert rows["b.jpg"]["action"] == "REVIEW_DUPLICATE"
    assert rows["b.jpg"]["reason"] == "looks like a.jpg, taken at another moment"
    assert rows["a.jpg"]["group_id"] == rows["b.jpg"]["group_id"] is not None
    keep_best(tmp_path / "manifest.sqlite")
    assert {r["user_decision"] for r in _rows(tmp_path / "manifest.sqlite").values()} == {""}


@pytest.mark.parametrize("copy", [
    {"seconds": 8 * 3600},
    {"seconds": 86400 * 30 + 1234},
    {"seconds": 1, "subsec": None},
    {"subsec": "81"},
    {"seconds": None, "subsec": "294"},
    {"seconds": 30, "subsec": "294", "camera": None},
], ids=["another time zone", "the moment of saving", "sub-seconds lost", "sub-seconds rounded", "no date",
        "camera name lost"])
def test_a_copy_with_another_date_stays_exact(tmp_path, copy):
    _photo(tmp_path / "a.jpg", 1)
    _photo(tmp_path / "b.jpg", 1, **{"quality": 90, **copy})
    rows = _scan(tmp_path).values()
    assert not [r for r in rows if "another moment" in r["reason"]]
    # A copy that brings no date of its own can be proven to be a later save.
    assert [r for r in rows if r["action"] == "EXACT" or r["reason"] == SAVED_AGAIN_REASON]


def test_equal_picture_data_outranks_the_dates(tmp_path):
    _photo(tmp_path / "a.jpg", 1)
    _photo(tmp_path / "b.jpg", 1, seconds=3, subsec="294")
    assert "EXACT" in {r["action"] for r in _scan(tmp_path).values()}


@pytest.mark.parametrize("change", [{"sha256": "a"}, {"exif_date": None}], ids=["same bytes", "one unknown date"])
def test_no_proof_of_two_shots(change):
    one, other = (
        HashResult(FileRecord(Path(name), "src", "jpeg"), name, None, T0, camera="maker|phone 1", subsec=subsec)
        for name, subsec in (("a", "808"), ("b", "294"))
    )
    assert is_other_shot(one, other)
    other = replace(other, **change)
    assert not is_other_shot(one, other) and not is_other_shot(other, one)


@pytest.mark.parametrize(("one", "other", "differ"), [
    ("808", "294", True),
    ("5", "487", False),         # rounded
    ("724647", "724", False),    # cut
    ("087", "87", False),        # a tool that read the digits as a number
    ("000", "294", False),       # emptied
    ("294", "295", False),       # rounded two ways
    ("294", "n/a", False),
    pytest.param("294", "8" * 5000, False, id="damaged field"),  # int() refuses it
])
def test_which_digits_name_another_moment(one, other, differ):
    a, b = (
        HashResult(FileRecord(Path(digits), "src", "jpeg"), digits, None, T0, camera="maker|phone 1", subsec=digits)
        for digits in (one, other)
    )
    assert is_other_shot(a, b) is is_other_shot(b, a) is differ


def test_another_shot_stays_and_only_its_byte_copy_goes(tmp_path):
    """Catches: the shot itself is marked for delete, because it looks like the first one."""
    _photo(tmp_path / "a.jpg", 1)
    _photo(tmp_path / "b.jpg", 2, seconds=3, subsec="294")
    (tmp_path / "c.jpg").write_bytes((tmp_path / "b.jpg").read_bytes())
    rows = _scan(tmp_path)
    assert [rows[name]["action"] for name in ("b.jpg", "c.jpg")] == ["REVIEW_DUPLICATE", "EXACT"]
    assert {name: r["user_decision"] for name, r in rows.items()} == {"a.jpg": "", "b.jpg": "", "c.jpg": "delete"}


def test_a_marked_copy_of_the_kept_file_stays_exact():
    """The kept file is a byte copy of this very shot; only the scan's original is another one."""
    def row(name: str, action: str, sha: str, **more) -> ManifestRow:
        return ManifestRow(name, "src", action, sha, None, None, None, "", group_id="g", **more)

    shot = row("b.jpg", "EXACT", "b", other_shot=True)
    rows = [row("a.jpg", "", "a"), shot, row("c.jpg", "KEEP", "b")]
    assert call_other_shots_similar(rows, {"b.jpg"}) == 0
    assert shot.action == "EXACT"
    assert call_other_shots_similar(rows, set()) == 1
    assert shot.action == "REVIEW_DUPLICATE"
