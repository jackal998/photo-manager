"""A group of two shots asks nothing (R-REVIEW-14): whole scans of made-up photos.

What can go wrong for the user: a real question that is hidden, a file that is marked, an
hour of comparing in every scan, and a scan that a damaged file or folder stops.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tempfile
import time

from PIL import Image, ImageEnhance
import pytest

from core.app_service import two_shots_pass
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.review_view import serialize_groups
from core.app_service.scan_runner import run_pipeline
from core.app_service.two_shots_pass import find_two_shots, open_questions
from core.models import PhotoGroup
from infrastructure.list_settings import GROUPING_WAYS, LOOK_ALIKES_AND_BURSTS
from infrastructure.manifest_repository import ManifestRepository
from infrastructure.two_shots_facts import TwoShotsMemory
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest
from tests.test_scan_runner import _SpyBus
from qa.web._two_shots import scene


@pytest.fixture(autouse=True)
def app_data(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path / "app"))
    return tmp_path / "app"


@pytest.fixture
def photos(tmp_path) -> Path:
    """``first.jpg`` with a date and ``second.jpg`` without: two shots."""
    folder = tmp_path / "photos"
    folder.mkdir()
    exif = Image.Exif()
    exif[0x8769] = {0x9003: datetime(2024, 6, 12, 20, 38).strftime("%Y:%m:%d %H:%M:%S")}
    scene().save(folder / "first.jpg", quality=92, exif=exif)
    scene(hand=4).save(folder / "second.jpg", quality=90)
    return folder


def _scan(photos: Path, cancel: _CancelToken | None = None) -> _SpyBus:
    bus = _SpyBus()
    config = ScanConfig(
        sources={"src": photos}, output_path=_list(photos), auto_select_enabled=True,
        auto_select_aggressive_delete=True,
    )
    run_pipeline(config, cancel or _CancelToken(), bus, shot_answers=TwoShotsMemory())
    return bus


def _list(photos: Path) -> Path:
    return photos.parent / "list.sqlite"


def _groups(photos: Path, way: str = LOOK_ALIKES_AND_BURSTS) -> list[dict]:
    items = list(ManifestRepository().load(str(_list(photos)), way))
    return serialize_groups([PhotoGroup(group_number=1, items=items)])


@pytest.mark.parametrize("way", GROUPING_WAYS)
def test_two_shots_ask_nothing_and_both_stay(photos, way):
    _scan(photos)
    [group] = _groups(photos, way)
    assert group["member_count"] == 2
    assert (group["question"], group["other_moments"]) == (None, True)
    assert {row["user_decision"] for row in group["items"]} == {""}
    assert "delete" not in {row["suggestion"] for row in group["items"]}


def test_an_edit_without_a_date_is_still_asked_about(photos):
    ImageEnhance.Brightness(scene()).enhance(1.15).save(photos / "second.jpg", quality=85)
    _scan(photos)
    [group] = _groups(photos)
    assert group["question"] is not None


def test_a_group_with_one_photo_that_may_be_a_copy_goes_on_asking(photos):
    ImageEnhance.Brightness(scene()).enhance(1.15).save(photos / "third.jpg", quality=85)
    _scan(photos)
    [group] = _groups(photos)
    assert group["member_count"] == 3 and group["question"] is not None


def test_the_next_scan_opens_no_photo_again_even_when_it_was_moved(photos, monkeypatch):
    _scan(photos)
    (photos / "second.jpg").rename(photos / "renamed.jpg")
    opened: list[Path] = []
    monkeypatch.setattr(two_shots_pass, "Photo", lambda path: opened.append(path))
    _scan(photos)
    assert (_groups(photos)[0]["question"], opened) == (None, [])


def test_out_of_time_the_question_stays_and_the_next_scan_answers_it(photos, monkeypatch):
    with monkeypatch.context() as hurry:
        hurry.setattr(two_shots_pass, "TIME_LIMIT_S", -1)
        bus = _scan(photos)
    assert any("1 group(s) were not compared" in line for line in bus.logs)
    assert _groups(photos)[0]["question"] is not None
    _scan(photos)
    assert _groups(photos)[0]["question"] is None


def test_cancel_while_comparing_leaves_the_old_list(photos, monkeypatch):
    _scan(photos)
    before = _list(photos).read_bytes()
    (photos.parent / "app" / "two_shots.sqlite").unlink()
    cancel = _CancelToken()
    monkeypatch.setattr(two_shots_pass, "are_two_shots", lambda one, other: cancel.request() or True)
    assert _scan(photos, cancel).failed_msgs == ["Scan cancelled."]
    assert _list(photos).read_bytes() == before


def test_a_photo_that_cannot_be_read_now_is_asked_about_and_tried_again(photos, monkeypatch):
    def gone(path: Path):
        raise OSError("the network drive is away")

    with monkeypatch.context() as away:
        away.setattr(two_shots_pass, "Photo", gone)
        _scan(photos)
    assert _groups(photos)[0]["question"] is not None
    _scan(photos)
    assert _groups(photos)[0]["question"] is None


def test_a_failure_of_this_step_does_not_cost_the_scan(photos, monkeypatch):
    """The temporary folder is full or closed to the app; the list goes elsewhere."""
    def full(*args, **kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", full)
    assert _scan(photos).finished_paths == [str(_list(photos))]
    assert _groups(photos)[0]["question"] is not None


def test_a_damaged_file_of_answers_does_not_stop_the_scan(photos, app_data):
    app_data.mkdir()
    (app_data / "two_shots.sqlite").write_bytes(b"no database" * 200)
    _scan(photos)
    assert _groups(photos)[0]["question"] is None
    assert list(TwoShotsMemory().read().values()) == [True]  # it is a good file again


def _list_of(folder: Path, *groups: list[str]) -> Path:
    """A list with these groups of similar photos without a date. The files do not exist."""
    rows = [
        ManifestRow(
            source_path=str(folder / name), source_label="s", source_hash=name, phash=None,
            action="REVIEW_DUPLICATE" if place else "", hamming_distance=None, duplicate_of=None, reason="",
            group_id=f"g{number}", score=0.9 - place / 1000, file_size_bytes=1,
            match_confidence="medium" if place else None, mtime="2026-04-01T10:00:00",
        )
        for number, names in enumerate(groups)
        for place, name in enumerate(names)
    ]
    write_manifest(rows, folder / "made.sqlite")
    return folder / "made.sqlite"


def test_a_large_group_is_left_to_the_user_at_once(tmp_path):
    """Frames of a video, or photos from a messenger: hundreds may look alike."""
    started = time.monotonic()
    large = [f"{number}.jpg" for number in range(150)]
    assert open_questions(_list_of(tmp_path, large)) == []
    assert time.monotonic() - started < 5
    assert len(open_questions(_list_of(tmp_path, large[:4]))) == 1


@pytest.mark.parametrize("other", ["b.dng", "b.tif", "b.mp4"])
def test_a_group_with_a_file_that_was_not_measured_is_not_compared(tmp_path, other):
    assert open_questions(_list_of(tmp_path, ["a.jpg", other])) == []


def test_after_cancel_no_other_photo_is_opened(tmp_path, monkeypatch):
    questions = open_questions(_list_of(tmp_path, *([f"{n}a.jpg", f"{n}b.jpg"] for n in range(40))))
    assert len(questions) == 40
    cancel, compared = _CancelToken(), []
    monkeypatch.setattr(two_shots_pass, "Photo", lambda path: path)
    monkeypatch.setattr(
        two_shots_pass, "are_two_shots", lambda one, other: compared.append(one) or cancel.request() or True
    )
    find_two_shots(questions, cancelled=cancel)
    assert 1 <= len(compared) <= two_shots_pass._WORKERS
