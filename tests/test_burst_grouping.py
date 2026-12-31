"""GROUPING_STRATEGY_VERSION "20" — burst grouping.

Shots of one camera (make and model) with gaps of at most 2 s are one group, even when
the pictures differ. The setting ("camera_run" or "content") only says whether a new
list opens with these groups, or with the look-alikes inside them.

The burst only joins groups. It never makes a file a duplicate, so it can never
make one a delete candidate, and the best copy of every picture inside a burst
stays protected.

Hashes: LEFT and RIGHT are 32 bits apart, so content never groups them.
"""

from __future__ import annotations

import random
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from core.app_service.review_service import load_review
from core.services.auto_select import (
    non_keepers_for_aggressive_delete,
    plan_auto_select,
    top_score_path_per_group,
)
from core.services.auto_select_rules import DEFAULT_RULES, LEGACY_RULES
from infrastructure.list_settings import LOOK_ALIKES, LOOK_ALIKES_AND_BURSTS, read_grouping
from scanner.dedup import BURST_JOIN_REASON, BURST_PREFIX, HashResult, classify
from scanner.exif import _record_to_extract, camera_text, extract_pil_scoring_signals
from scanner.scoring import apply_scoring_to_rows
from tests.test_dedup_hint_edges import _hr

LEFT = "00000000ffffffff"
LEFT_NEAR = "00000001fffffffe"   # 2 bits from LEFT
RIGHT = "0000ffffffff0000"       # 32 bits from LEFT
THIRD = "00ff00ff00ff00ff"       # 32 bits from both
T0 = datetime(2024, 6, 12, 20, 38, 0)
PHONE = "maker|phone 1"
OTHER = "maker|phone 2"


def _shot(name: str, phash: str, sec: float | None, camera: str | None = PHONE,
          sha: str | None = None, file_type: str = "jpeg") -> HashResult:
    date = None if sec is None else T0 + timedelta(seconds=sec)
    hr = _hr(f"/a/{name}", sha or name, phash, date, file_type=file_type)
    return replace(hr, camera=camera, dhash=phash)


def _classified(records: list[HashResult], **kwargs) -> dict:
    rows = classify(records, source_priority={"src_a": 0}, **kwargs)
    return {Path(r.source_path).name: r for r in rows}


class TestWhichShotsJoin:
    def test_one_camera_two_seconds_apart_is_one_group(self):
        rows = _classified([_shot("a.jpg", LEFT, 0), _shot("b.jpg", RIGHT, 2)])
        assert rows["a.jpg"].group_id is not None
        assert rows["a.jpg"].group_id == rows["b.jpg"].group_id
        assert {r.reason for r in rows.values()} == {BURST_JOIN_REASON}

    @pytest.mark.parametrize(("shots", "together"), [(4, True), (5, False)])
    def test_a_short_burst_is_one_group_and_a_long_one_must_show_one_scene(self, shots, together):
        """GROUPING 24. These pictures have nothing in common (tests/test_one_scene.py has
        some that do), so a longer run falls into pairs of neighbours."""
        hashes = [f"{digit}{other}" * 8 for digit, other in ("0f", "f0", "3c", "c3", "a5")]
        rows = _classified([_shot(f"{n}.jpg", hashes[n], 2 * n) for n in range(shots)])
        groups = {r.group_id for r in rows.values()}
        assert (len(groups) == 1 and None not in groups) == together

    @pytest.mark.parametrize("second", [
        pytest.param(_shot("b.jpg", RIGHT, 3), id="three-seconds-apart"),
        pytest.param(_shot("b.jpg", RIGHT, 1, camera=OTHER), id="another-camera"),
        pytest.param(_shot("b.jpg", RIGHT, 1, camera=None), id="no-camera"),
        pytest.param(_shot("b.jpg", RIGHT, None), id="no-date"),
    ])
    def test_not_a_burst(self, second):
        rows = _classified([_shot("a.jpg", LEFT, 0), second])
        assert [r.group_id for r in rows.values()] == [None, None]

    def test_two_files_without_camera_never_join_each_other(self):
        """Chat images and screenshots saved in the same second are unrelated."""
        rows = _classified([
            _shot("a.jpg", LEFT, 0, camera=None), _shot("b.jpg", RIGHT, 0, camera=None),
        ])
        assert [r.group_id for r in rows.values()] == [None, None]

    def test_a_lone_live_photo_stays_ungrouped(self):
        """The clip carries the same camera and second as its still."""
        still = replace(_shot("p.heic", LEFT, 0, file_type="heic"), content_identifier="CID")
        clip = replace(
            _shot("p.mov", LEFT, 0, file_type="mov"), phash=None, dhash=None,
            content_identifier="CID",
        )
        rows = _classified([still, clip])
        assert [r.group_id for r in rows.values()] == [None, None]

    def test_a_burst_never_splits_a_content_group(self):
        """a and its near-duplicate a2 are one picture; the clip and the edit b
        belong to a's capture and join it. b also sits in a later burst with n. The
        burst must bring n in, not pull b and the clip out."""
        records = [
            replace(_shot("a.heic", LEFT, 0, file_type="heic"), content_identifier="CID"),
            _shot("a2.jpg", LEFT_NEAR, 0),
            replace(_shot("a.mov", LEFT, 0, file_type="mov"), phash=None, dhash=None,
                    content_identifier="CID"),
            replace(_shot("b.heic", RIGHT, 100, file_type="heic"), content_identifier="CID"),
            _shot("n.jpg", THIRD, 101),
        ]
        content = _classified(records, group_bursts=False)
        assert content["n.jpg"].group_id is None
        assert len({content[n].group_id for n in ("a.heic", "a2.jpg", "a.mov", "b.heic")}) == 1
        assert len({r.group_id for r in _classified(records).values()} - {None}) == 1
        assert None not in {r.group_id for r in _classified(records).values()}

    def test_result_does_not_depend_on_record_order(self):
        records = [
            _shot("a.jpg", LEFT, 0), _shot("a2.jpg", LEFT_NEAR, 1), _shot("b.jpg", RIGHT, 2),
            _shot("c.jpg", THIRD, 9),
        ]
        expected = _classified(records)
        for seed in range(5):
            shuffled = records[:]
            random.Random(seed).shuffle(shuffled)
            assert _classified(shuffled) == expected


class TestWithoutBursts:
    def test_different_pictures_of_one_burst_stay_apart(self):
        rows = _classified(
            [_shot("a.jpg", LEFT, 0), _shot("b.jpg", RIGHT, 1)], group_bursts=False
        )
        assert [r.group_id for r in rows.values()] == [None, None]
        assert {r.reason for r in rows.values()} == {"unique"}

    def test_similar_pictures_still_group(self):
        rows = _classified(
            [_shot("a.jpg", LEFT, 0), _shot("a2.jpg", LEFT_NEAR, 1)], group_bursts=False
        )
        assert len({r.group_id for r in rows.values()} - {None}) == 1
        assert {r.content_group_id for r in rows.values()} == {None}


class TestVerdicts:
    """Joining a burst is not a duplicate verdict."""

    def test_a_joined_frame_is_undecided(self):
        rows = _classified([_shot("a.jpg", LEFT, 0), _shot("b.jpg", RIGHT, 1)])
        assert {(r.action, r.match_confidence) for r in rows.values()} == {("", None)}

    def test_long_burst_becomes_one_keep_all_stack(self):
        rows = _classified([
            _shot("a.jpg", LEFT, 0), _shot("a2.jpg", LEFT_NEAR, 1), _shot("b.jpg", RIGHT, 3),
        ])
        for row in rows.values():
            assert row.action == ""
            assert row.reason.startswith(BURST_PREFIX + "3 frames over 3 s")
            assert row.reason.count(BURST_PREFIX) == 1

    def test_smaller_stack_is_restated_not_nested(self):
        """a, a2, a3 are a stack by content already; b makes it a longer one."""
        rows = _classified([
            _shot("a.jpg", LEFT, 0), _shot("a2.jpg", LEFT_NEAR, 2),
            _shot("a3.jpg", "00000003fffffffc", 4), _shot("b.jpg", RIGHT, 6),
        ])
        for row in rows.values():
            assert row.reason.startswith(BURST_PREFIX + "4 frames over 6 s")
            assert row.reason.count(BURST_PREFIX) == 1

    def test_byte_copy_inside_a_burst_stays_an_exact_copy(self):
        records = [
            _shot("a.jpg", LEFT, 0, sha="same"), _shot("copy.jpg", LEFT, 0, sha="same"),
            _shot("b.jpg", RIGHT, 2), _shot("c.jpg", THIRD, 4),
        ]
        for grouped in (True, False):
            assert _classified(records, group_bursts=grouped)["copy.jpg"].action == "EXACT"

    def test_burst_rule_off_keeps_the_near_duplicate_verdict(self):
        rows = _classified([
            _shot("a.jpg", LEFT, 0), _shot("a2.jpg", LEFT_NEAR, 1), _shot("b.jpg", RIGHT, 3),
        ], burst_stacks=False)
        assert sorted(r.action for r in rows.values()) == ["", "", "REVIEW_DUPLICATE"]
        assert len({r.group_id for r in rows.values()}) == 1


def _scored(rows: dict, scores: dict[str, float]) -> list:
    for name, row in rows.items():
        row.score = scores[name]
    return list(rows.values())


def _names(paths: set[str]) -> set[str]:
    return {Path(p).name for p in paths}


class TestDeletesInsideABurst:
    def test_frames_that_only_the_burst_joined_are_never_deleted(self):
        rows = _scored(
            _classified([
                _shot("a.jpg", LEFT, 0), _shot("b.jpg", RIGHT, 1), _shot("c.jpg", THIRD, 2),
            ]),
            {"a.jpg": 0.9, "b.jpg": 0.1, "c.jpg": 0.2},
        )
        keepers = top_score_path_per_group(rows)
        assert _names(keepers) == {"a.jpg"}
        assert non_keepers_for_aggressive_delete(rows, keepers, rules=LEGACY_RULES) == set()

    def test_best_copy_of_every_picture_is_protected(self):
        """The group's keeper is x. The other picture's better file is b_best, which
        the engine calls the duplicate of b_worse. With one keeper per burst,
        b_best would go and b_worse would stay."""
        records = [
            _shot("x.jpg", RIGHT, 0), _shot("b_worse.jpg", LEFT, 1),
            _shot("b_zbest.jpg", LEFT_NEAR, 1),
        ]
        scores = {"x.jpg": 0.9, "b_worse.jpg": 0.2, "b_zbest.jpg": 0.8}
        rows = _classified(records)
        assert rows["b_zbest.jpg"].action == "REVIEW_DUPLICATE"
        rows["b_zbest.jpg"].action = "EXACT"  # a similar photo is never marked anyway
        assert len({r.group_id for r in rows.values()}) == 1
        scored = _scored(rows, scores)
        keepers = top_score_path_per_group(scored)
        assert _names(keepers) == {"x.jpg"}
        assert non_keepers_for_aggressive_delete(scored, keepers, rules=LEGACY_RULES) == set()

    def test_the_mode_adds_no_delete(self):
        """Random libraries, scored as the scan scores them: whatever content mode
        would keep, the burst mode keeps. One exception loses nothing: a group that
        needs a look in content mode may need none as a burst, and its original
        then goes when a file with the same bytes stays (R-SCAN-14)."""
        near = [LEFT, LEFT_NEAR, "00000003fffffffc"]
        joined = deleted = 0
        for seed in range(60):
            rng = random.Random(seed)
            records = [
                _shot(
                    f"{i:02d}.jpg", rng.choice([*near, RIGHT, THIRD]), rng.randrange(0, 14),
                    camera=rng.choice([PHONE, PHONE, OTHER, None]), sha=f"s{rng.randrange(9)}",
                )
                for i in range(12)
            ]
            # One content per sha, as in a real library.
            first = {}
            records = [
                replace(r, phash=first.setdefault(r.sha256, r).phash,
                        dhash=first[r.sha256].phash, exif_date=first[r.sha256].exif_date,
                        camera=first[r.sha256].camera)
                for r in records
            ]
            facts = {
                f"{i:02d}.jpg": {
                    "pixel_width": rng.choice([1000, 2000, 4000]), "pixel_height": 1000,
                    "file_size_bytes": rng.randrange(1, 9) * 1000,
                    "gps_present": rng.random() < 0.5, "exif_tag_count": rng.randrange(16),
                }
                for i in range(12)
            }
            for rules, level in ((LEGACY_RULES, "medium"), (DEFAULT_RULES, "high")):
                deletes = {}
                kept_bytes = set()
                for grouped in (True, False):
                    named = _classified(records, group_bursts=grouped)
                    rows = [replace(row, **facts[name]) for name, row in named.items()]
                    apply_scoring_to_rows(rows, {})
                    joined += any(r.content_group_id for r in rows)
                    deletes[grouped] = plan_auto_select(
                        rows, aggressive=True, confirm_below=level, rules=rules
                    )[1]
                    if grouped:
                        kept_bytes = {r.source_hash for r in rows if r.source_path not in deletes[True]}
                        bytes_of = {r.source_path: r.source_hash for r in rows}
                extra = deletes[True] - deletes[False]
                assert {bytes_of[p] for p in extra} <= kept_bytes, (seed, level)
                deleted += len(deletes[True])
        assert joined and deleted  # the libraries really had bursts and deletes


class TestCameraName:
    def test_both_readers_give_one_name(self):
        exif = Image.Exif()
        exif[271], exif[272] = "Maker ", "Phone 1\x00"
        image = Image.new("RGB", (8, 8))
        image.getexif().update(exif)
        from_pil = extract_pil_scoring_signals(image)["camera"]
        from_exiftool = _record_to_extract(
            Path("/x.heic"), {"EXIF:Make": "MAKER", "EXIF:Model": "Phone  1"}
        ).camera
        assert from_pil == from_exiftool == PHONE

    def test_a_make_without_a_model_is_no_camera(self):
        assert camera_text("Maker", None) is None
        assert camera_text("Maker", " \x00") is None
        assert camera_text(None, 2000) == "|2000"


def _photo(
    path: Path, seed: int, second: int, software: str = "one", scale: int = 1, gps: bool = False
) -> None:
    """A picture with its own block pattern, taken by one camera at ``second``."""
    rng = random.Random(seed)
    image = Image.new("RGB", (256, 192))
    draw = ImageDraw.Draw(image)
    for y in range(0, 192, 32):
        for x in range(0, 256, 32):
            draw.rectangle(
                [x, y, x + 31, y + 31], fill=tuple(rng.randrange(256) for _ in range(3))
            )
    exif = Image.Exif()
    exif[271], exif[272], exif[305] = "Maker", "Phone 1", software
    exif.get_ifd(0x8769)[36867] = f"2024:06:15 10:30:{second:02d}"
    if gps:
        exif.get_ifd(0x8825).update({1: "N", 2: (25.0, 2.0, 0.0), 3: "E", 4: (121.0, 30.0, 0.0)})
    image = image.resize((256 * scale, 192 * scale), Image.Resampling.NEAREST)
    image.save(path, "JPEG", quality=95, exif=exif.tobytes())


class TestThroughTheScan:
    """Files on disk to the written manifest, then Keep best on the result."""

    def _scan(
        self, tmp_path: Path, mode: str, seconds: tuple[int, ...] = (0, 1, 10), copy: bool = False,
        **settings: bool,
    ) -> Path:
        from core.app_service.cancel_token import _CancelToken
        from core.app_service.dtos import ScanConfig
        from core.app_service.scan_runner import run_pipeline
        from tests.test_scan_runner import _SpyBus

        src = tmp_path / "src"
        src.mkdir()
        for i, second in enumerate(seconds):
            _photo(src / f"{i}.jpg", seed=i, second=second)
        if copy:  # same pixels, other bytes
            _photo(src / "0copy.jpg", seed=0, second=seconds[0], software="two")
        out = tmp_path / "manifest.sqlite"
        run_pipeline(
            ScanConfig(sources={"src": src}, output_path=out, burst_grouping=mode, **settings),
            _CancelToken(), _SpyBus(),
        )
        return out

    @staticmethod
    def _rows(manifest: Path) -> dict[str, tuple]:
        with sqlite3.connect(manifest) as conn:
            return {
                Path(p).name: (group, content, similarity, decision)
                for p, group, content, similarity, decision in conn.execute(
                    "SELECT source_path, group_id, content_group_id, similarity, user_decision"
                    " FROM migration_manifest"
                )
            }

    def test_camera_run_groups_the_burst_and_measures_it(self, tmp_path):
        from tests.keep_best import keep_best

        manifest = self._scan(tmp_path, "camera_run")
        rows = self._rows(manifest)
        assert rows["0.jpg"][0] is not None
        assert rows["0.jpg"][0] == rows["1.jpg"][0]
        assert rows["2.jpg"][0] is None  # nine seconds later
        assert rows["0.jpg"][1] != rows["1.jpg"][1]
        # Every group shows how alike its pictures look, a burst too.
        numbers = sorted(rows[n][2] for n in ("0.jpg", "1.jpg"))
        assert numbers[1] == 100 and numbers[0] < 100

        keep_best(manifest)
        assert "delete" not in {r[3] for r in self._rows(manifest).values()}

    @pytest.mark.parametrize("mode", ["camera_run", "content"])
    def test_pixel_identical_copy_in_a_long_burst_stays_exact(self, tmp_path, mode):
        """A joined run longer than 2 s is a keep-all stack. A re-saved copy of one
        frame is still a copy there, or the burst mode would hide it from
        auto-select."""
        manifest = self._scan(tmp_path, mode, seconds=(0, 2, 4), copy=True)
        with sqlite3.connect(manifest) as conn:
            actions = [a for (a,) in conn.execute("SELECT action FROM migration_manifest")]
        assert sorted(actions) == ["", "", "", "EXACT"]

    @pytest.mark.parametrize("rescored", [False, True])
    @pytest.mark.parametrize("mode", ["camera_run", "content"])
    def test_keep_best_never_trades_the_full_size_photo_for_a_small_copy(
        self, tmp_path, mode, rescored
    ):
        """The small copy has GPS, the full-size photo does not. A bigger picture in
        the same burst must not shrink the size difference between the two until GPS
        decides. A rescore must not either."""
        from tests.keep_best import keep_best
        from core.app_service.cancel_token import _CancelToken
        from core.app_service.dtos import ScanConfig
        from core.app_service.scan_runner import run_pipeline
        from infrastructure.manifest_repository import ManifestRepository
        from tests.test_scan_runner import _SpyBus

        for label in ("a", "b"):
            (tmp_path / label).mkdir()
        _photo(tmp_path / "a/small.jpg", seed=0, second=0, gps=True)
        _photo(tmp_path / "b/full.jpg", seed=0, second=0, scale=2)
        _photo(tmp_path / "a/other.jpg", seed=1, second=1, scale=8)
        out = tmp_path / "manifest.sqlite"
        run_pipeline(
            ScanConfig(
                sources={"a": tmp_path / "a", "b": tmp_path / "b"}, output_path=out,
                source_priority={"a": 0, "b": 1}, burst_grouping=mode,
            ),
            _CancelToken(), _SpyBus(),
        )
        assert self._rows(out)["small.jpg"][0] == self._rows(out)["full.jpg"][0] is not None
        if rescored:
            assert ManifestRepository().rescore(str(out)) > 0
        keep_best(out)
        assert self._rows(out)["full.jpg"][3] != "delete"

    def test_keep_best_spares_the_best_copy_of_the_other_picture(self, tmp_path):
        """Keep best reads the pictures of a burst from the manifest. Picture 0 has a
        copy that scores higher than its original, and picture 1 is the group's
        keeper: deleting the copy would keep the worse file."""
        from tests.keep_best import keep_best

        manifest = self._scan(tmp_path, "camera_run", seconds=(0, 1), copy=True)
        with sqlite3.connect(manifest) as conn:
            copy_path = conn.execute(
                "SELECT source_path FROM migration_manifest WHERE action = 'EXACT'"
            ).fetchone()[0]
            conn.execute("UPDATE migration_manifest SET score = 0.1")
            conn.execute(
                "UPDATE migration_manifest SET score = 0.5 WHERE source_path = ?", (copy_path,)
            )
            conn.execute("UPDATE migration_manifest SET score = 0.9 WHERE source_path LIKE '%1.jpg'")
        keep_best(manifest)
        assert "delete" not in {r[3] for r in self._rows(manifest).values()}

    def test_the_setting_changes_the_way_the_list_opens_and_nothing_else(self, tmp_path):
        """A scan for "look-alikes" once left the burst out of the file, so nobody could
        go on with the bursts without another scan."""
        lists = {}
        for mode, way in (("camera_run", LOOK_ALIKES_AND_BURSTS), ("content", LOOK_ALIKES)):
            (tmp_path / mode).mkdir()
            manifest = self._scan(
                tmp_path / mode, mode, copy=True,
                auto_select_enabled=True, auto_select_aggressive_delete=True,
            )
            with sqlite3.connect(manifest) as conn:
                assert read_grouping(conn) == way
                judged = {
                    Path(path).name: rest
                    for path, *rest in conn.execute(
                        "SELECT source_path, action, score, user_decision FROM migration_manifest"
                    )
                }
            assert "delete" in {decision for _, _, decision in judged.values()}
            shown = load_review(str(manifest))
            assert shown["grouping"] == way
            files = [{i["basename"] for i in g["items"]} for g in shown["groups"]]
            assert files == ([{"0.jpg", "0copy.jpg", "1.jpg"}] if way != LOOK_ALIKES else [{"0.jpg", "0copy.jpg"}])
            # Two folders, so the groups have other names; what they hold is the same.
            lists[mode] = {
                name: (Path(group).name if group else group, *rest, judged[name])
                for name, (group, _, *rest) in self._rows(manifest).items()
            }
        assert lists["camera_run"] == lists["content"]


class TestSetting:
    def test_default_and_junk_resolve_to_the_whole_burst(self):
        from app.web.models import WebScanRequest

        for stored in (None, "junk", 3):
            resolved = WebScanRequest(sources={"D": "/x"}, output_path="/o").resolved_with(
                {"scan.burst_grouping": stored}
            )
            assert resolved.to_config().burst_grouping == "camera_run"

    def test_stored_mode_reaches_the_scan_and_the_request_wins(self):
        from app.web.models import WebScanRequest

        stored = {"scan.burst_grouping": "content"}
        body = {"sources": {"D": "/x"}, "output_path": "/o"}
        assert (
            WebScanRequest(**body).resolved_with(stored).to_config().burst_grouping == "content"
        )
        asked = WebScanRequest(**body, burst_grouping="camera_run").resolved_with(stored)
        assert asked.to_config().burst_grouping == "camera_run"
