"""``scripts/scan_replay.py``: a replay must give what the scan gave.

A replay that is wrong without saying so would approve a change that splits groups or
marks files, so what matters is that it equals a real scan, and that ``compare``
notices what the owner does not allow."""
from __future__ import annotations

import contextlib
import json
import random
import shutil
import sqlite3
from dataclasses import fields, replace
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

import scripts.scan_replay as tool
from core.app_service.dtos import ScanConfig
from core.app_service.small_copy_pass import REASON
from core.services.auto_select_rules import DEFAULT_RULES
from qa.web._small_copy import write_small_copy
from scanner.dedup import HashResult
from scanner.facts import Fingerprint
from scanner.grey_store import GreyBytes, GreySigStore
from scanner.media_extract import MediaExtract
from scanner.walker import FileRecord
from tests.test_other_shot import _photo


def _run(*args: object) -> int:
    return tool.main([str(a) for a in args])


def _rows(manifest: Path) -> dict[str, sqlite3.Row]:
    with contextlib.closing(sqlite3.connect(manifest)) as db:
        db.row_factory = sqlite3.Row
        return {Path(r["source_path"]).name: r for r in db.execute("SELECT * FROM migration_manifest")}


@pytest.fixture(scope="module")
def scanned(tmp_path_factory) -> Path:
    """One real scan with its facts: a scene with a copy and two other shots, a photo
    with two byte copies, and a photo with a small copy that has no date."""
    root = tmp_path_factory.mktemp("replay")
    photos = root / "family photos"
    photos.mkdir()
    _photo(photos / "one.jpg", 1)
    _photo(photos / "one saved again.jpg", 1, quality=80)
    _photo(photos / "two.jpg", 2, seconds=1, subsec="294")
    _photo(photos / "much later.jpg", 3, seconds=86400, subsec="111")
    dots = Image.frombytes("RGB", (12, 9), random.Random(5).randbytes(12 * 9 * 3))
    exif = Image.Exif()
    exif[0x9003] = "2020:01:01 10:00:00"
    dots.resize((800, 600)).save(photos / "dots.jpg", exif=exif)
    shutil.copy(photos / "dots.jpg", photos / "dots copy.jpg")
    shutil.copy(photos / "dots.jpg", photos / "dots second copy.jpg")
    small = photos / "sent"
    small.mkdir()
    write_small_copy(small)
    request = {
        "sources": {"family": str(photos)}, "output_path": "",
        "auto_select_enabled": True, "auto_select_aggressive_delete": True,
    }
    (root / "scan.json").write_text(json.dumps(request), encoding="utf-8")
    assert _run("export", "--request", root / "scan.json", "--facts", root / "facts.sqlite",
                "--out", root / "scan.sqlite") == 0
    return root


def test_a_replay_is_the_scan_and_needs_no_photo(scanned, tmp_path, capfd):
    rows = _rows(scanned / "scan.sqlite")
    # The scan must have something to get wrong.
    assert {"EXACT", "REVIEW_DUPLICATE", "KEEP"} <= {r["action"] for r in rows.values()}
    assert "delete" in {r["user_decision"] for r in rows.values()}
    assert REASON in {r["reason"] for r in rows.values()}

    photos = scanned / "family photos"
    photos.rename(scanned / "gone")
    try:
        assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", tmp_path / "again.sqlite") == 0
    finally:
        (scanned / "gone").rename(photos)
    capfd.readouterr()
    assert _run("compare", scanned / "scan.sqlite", tmp_path / "again.sqlite", "--same") == 0
    said = capfd.readouterr()
    assert "small-copy hint of 1 files" in said.out
    assert "family" not in said.out + said.err and ".jpg" not in said.out + said.err


def test_every_fact_comes_back(tmp_path):
    """A field that is lost on the way would only show in a library that needs it."""
    photo, video = tmp_path / "a.heic", tmp_path / "a.mov"
    full = HashResult(
        FileRecord(photo, "src", "heic", (photo, video), True, 1_700_000_000_123_456_789, (7, 8), 9),
        "sha", "00ff", datetime(2024, 1, 2, 3, 4, 5), "0f0f", "1,2,3", 40, 30,
        {"exif_date": datetime(2024, 1, 2), "gps_present": True, "exif_tag_count": 0}, 0.1 + 0.2,
        b"\x00\xff" * 1536, GreyBytes(bytes(range(256)) * 64), None, "CID", "maker|phone", "05",
        Fingerprint(b"\x01\x02", frozenset({("lat", 1.1), ("text", "x")})),
    )
    unset = {f.name for f in fields(full) if getattr(full, f.name) is None}
    assert unset == {"thumb"}  # a new field needs a value above
    bare = HashResult(FileRecord(video, "src", "mov"), "sha2", None, None)
    extract = MediaExtract(photo, "heic", exif_date=datetime(2024, 1, 2), subsec_time_original="05",
                           gps_present=False, extracted_by={"pil", "hasher"})
    config = ScanConfig(sources={}, output_path=tmp_path / "x", source_priority={"src": 3},
                        auto_select_rules=replace(DEFAULT_RULES, b4=False))
    tool.write_facts(tmp_path / "facts", config, [full, bare], {photo: extract})

    greys = GreySigStore()
    try:
        settings, _, (first, second), extracts = tool.read_facts(tmp_path / "facts", greys)
        assert first.grey128.bytes() == full.grey128.bytes()
    finally:
        greys.close_and_delete()
    assert replace(first, grey128=full.grey128) == full
    assert second == bare
    assert extracts == {photo: extract}
    assert ScanConfig(sources={}, output_path=tmp_path / "x", **settings) == config


@pytest.mark.parametrize("damage", [
    "UPDATE about SET shape = replace(shape, '\"hash_recipe\": \"', '\"hash_recipe\": \"0')",
    "UPDATE about SET shape = replace(shape, '\"subsec\", ', '')",
    "DELETE FROM file WHERE id = 0",
], ids=["another hash recipe", "a field added since", "not complete"])
def test_facts_that_do_not_fit_are_refused(scanned, tmp_path, capfd, damage):
    facts = tmp_path / "facts.sqlite"
    shutil.copy(scanned / "facts.sqlite", facts)
    with contextlib.closing(sqlite3.connect(facts)) as db:
        assert db.execute(damage).rowcount == 1
        db.commit()
    assert _run("replay", "--facts", facts, "--out", tmp_path / "again.sqlite") == 2
    assert "export" in capfd.readouterr().out
    assert not (tmp_path / "again.sqlite").exists()


def test_nothing_is_overwritten_or_written_into_the_repository(scanned, tmp_path):
    lists = tmp_path / "my list.sqlite"
    lists.write_bytes(b"the owner's decisions")
    assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", lists) == 2
    assert lists.read_bytes() == b"the owner's decisions"
    inside = tool.REPO / "again.sqlite"
    assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", inside) == 2
    assert not inside.exists()


def test_an_error_names_no_file(scanned, tmp_path, capfd):
    broken = tmp_path / "secret name.sqlite"
    broken.write_bytes(b"not a database" * 100)
    assert _run("compare", broken, scanned / "scan.sqlite") == 2
    said = capfd.readouterr()
    assert "ERROR" in said.out and "secret" not in said.out + said.err


@pytest.mark.parametrize(("change", "number"), [
    ("UPDATE migration_manifest SET group_id = NULL, user_decision = '' WHERE source_path LIKE '%/dots copy.jpg'",
     "1 split"),
    ("UPDATE migration_manifest SET user_decision = 'delete' WHERE source_path LIKE '%two.jpg'", "1 added"),
    ("DELETE FROM migration_manifest WHERE source_path LIKE '%much later.jpg'", "1 missing"),
], ids=["a group is split", "a mark is added", "a file is missing"])
def test_compare_refuses_what_the_owner_does_not_allow(scanned, tmp_path, capfd, change, number):
    after = tmp_path / "after.sqlite"
    shutil.copy(scanned / "scan.sqlite", after)
    with contextlib.closing(sqlite3.connect(after)) as db:
        assert db.execute(change).rowcount == 1
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert _run("compare", scanned / "scan.sqlite", after) == 1
    assert number in capfd.readouterr().out


def test_compare_lets_groups_grow_but_not_when_asked_for_the_same(scanned, tmp_path):
    after = tmp_path / "after.sqlite"
    shutil.copy(scanned / "scan.sqlite", after)
    with contextlib.closing(sqlite3.connect(after)) as db:
        db.execute("UPDATE migration_manifest SET group_id = 'one' WHERE group_id IS NOT NULL")
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert _run("compare", scanned / "scan.sqlite", after) == 0
    assert _run("compare", scanned / "scan.sqlite", after, "--same") == 1
