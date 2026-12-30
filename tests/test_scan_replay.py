"""``scripts/scan_replay.py``: a replay must give what the scan gave.

A replay that is wrong without saying so would approve a change that splits groups or
marks files, so what matters is that it equals a real scan, and that ``compare``
notices what the owner does not allow."""
from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
from dataclasses import fields, replace
from datetime import datetime
from pathlib import Path

import pytest
from loguru import logger
from PIL import Image

import scripts.scan_replay as tool
from core.app_service.dtos import ScanConfig
from core.app_service.small_copy_pass import REASON
from core.app_service.video_pass import SameVideos
from core.services.auto_select_rules import DEFAULT_RULES
from infrastructure.list_settings import (
    LOOK_ALIKES,
    LOOK_ALIKES_AND_BURSTS,
    read_grouping,
    write_grouping,
)
from qa.web._small_copy import camera_exif, write_small_copy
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


def _changed(source: Path, target: Path, change: str) -> Path:
    shutil.copy(source, target)
    with contextlib.closing(sqlite3.connect(target)) as db:
        assert db.execute(change).rowcount >= 1
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return target


@pytest.fixture(scope="module")
def scanned(tmp_path_factory) -> Path:
    """One real scan with its facts, by the command line: a scene with a copy and two
    other shots, a photo with byte copies, a photo with a small copy that has no date,
    and a tiny copy, which the scan logs by its name.

    The settings are not the defaults and change the result: the list opens in the
    stricter way of grouping, and the priority decides which of the byte copies is the
    original."""
    root = tmp_path_factory.mktemp("replay")
    old, new = root / "family photos" / "old", root / "family photos" / "new"
    old.mkdir(parents=True)
    new.mkdir()
    _photo(old / "one.jpg", 1)
    _photo(old / "one saved again.jpg", 1, quality=80)
    _photo(old / "two.jpg", 2, seconds=1, subsec="294")
    _photo(old / "much later.jpg", 3, seconds=86400, subsec="111")
    dots = Image.frombytes("RGB", (12, 9), random.Random(5).randbytes(12 * 9 * 3))
    taken = camera_exif()
    taken.get_ifd(0x8769)[0x9003] = "2001:02:03 04:05:06"  # no burst with the receipt
    dots.resize((800, 600)).save(old / "dots.jpg", exif=taken)
    shutil.copy(old / "dots.jpg", new / "dots copy.jpg")
    shutil.copy(old / "dots.jpg", new / "dots second copy.jpg")
    photo, _ = write_small_copy(new)
    with Image.open(photo) as image:
        image.resize((300, 400)).save(new / "tiny.jpg", quality=78)
    request = {
        "sources": {"old": str(old), "new": str(new)}, "output_path": "",
        "source_priority": {"old": 1, "new": 0}, "burst_grouping": "content",
        "auto_select_enabled": True, "auto_select_aggressive_delete": True,
    }
    # Windows PowerShell puts a mark at the start of a UTF-8 file.
    (root / "scan.json").write_text(json.dumps(request), encoding="utf-8-sig")
    done = subprocess.run(
        [sys.executable, tool.__file__, "export", "--request", root / "scan.json",
         "--facts", root / "facts.sqlite", "--out", root / "scan.sqlite"],
        capture_output=True, text=True, check=False, timeout=120,
    )
    assert done.returncode == 0, done.stdout
    (root / "said.txt").write_text(done.stdout + done.stderr, encoding="utf-8")
    return root


def test_a_replay_is_the_scan_and_needs_no_photo(scanned, tmp_path, capfd):
    rows = _rows(scanned / "scan.sqlite")
    # The scan must have something to get wrong.
    assert {"EXACT", "REVIEW_DUPLICATE", "KEEP"} <= {r["action"] for r in rows.values()}
    assert "delete" in {r["user_decision"] for r in rows.values()}
    assert REASON in {r["reason"] for r in rows.values()}
    assert rows["dots.jpg"]["group_id"] != rows["a_photo.jpg"]["group_id"]
    with contextlib.closing(sqlite3.connect(scanned / "scan.sqlite")) as db:
        assert read_grouping(db) == LOOK_ALIKES
    assert "duplicate of dots copy.jpg" in rows["dots.jpg"]["reason"]

    photos = scanned / "family photos"
    photos.rename(scanned / "gone")
    try:
        assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", tmp_path / "again.sqlite") == 0
    finally:
        (scanned / "gone").rename(photos)
    capfd.readouterr()
    assert _run("compare", scanned / "scan.sqlite", tmp_path / "again.sqlite", "--same") == 0
    assert "small-copy hint of 1 files" in capfd.readouterr().out

    # A lost setting changes no row, only the way in which the list opens.
    with contextlib.closing(sqlite3.connect(tmp_path / "again.sqlite")) as db:
        write_grouping(db, LOOK_ALIKES_AND_BURSTS)
        db.commit()
    assert _run("compare", scanned / "scan.sqlite", tmp_path / "again.sqlite", "--same") == 1
    assert "Opens grouped by: look_alikes -> look_alikes_and_bursts" in capfd.readouterr().out

    # With the photos there it does not read them either: that would bring the hint back.
    assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", tmp_path / "third.sqlite") == 0
    assert REASON not in {r["reason"] for r in _rows(tmp_path / "third.sqlite").values()}


def test_the_export_names_no_file(scanned):
    """The scan logs the tiny copy by its path, which must not get out."""
    said = (scanned / "said.txt").read_text(encoding="utf-8")
    assert "kept the facts of 10 files" in said
    assert ".jpg" not in said and "family" not in said


def test_a_log_line_does_not_break_a_good_run(monkeypatch, capfd):
    """A Windows console refuses every write and flush once descriptor 2 leads
    elsewhere, so nothing may reach the old ``sys.stderr`` meanwhile."""
    nowhere = os.stat(os.devnull)

    class Console(io.StringIO):
        def write(self, text: str) -> int:
            assert not os.path.samestat(os.fstat(2), nowhere)
            return super().write(text)

    console = Console()
    monkeypatch.setattr(sys, "stderr", console)
    sink = logger.add(console, catch=False)
    try:
        with tool._silent_log():
            logger.warning("a name")
            logging.getLogger("scanner").warning("a name")
            print("a name", file=sys.stderr)
            os.write(2, b"a name")  # as a worker process or a picture library does
        assert console.getvalue() == "" == capfd.readouterr().err
        logger.warning("heard again")
        assert "heard again" in console.getvalue()
    finally:
        logger.remove(sink)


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
    same = SameVideos([("one.mp4", "two.mp4")], 3)
    tool.write_facts(tmp_path / "facts", config, [full, bare], {photo: extract}, same)

    greys = GreySigStore()
    try:
        settings, _, (first, second), extracts, same_videos = tool.read_facts(tmp_path / "facts", greys)
        assert first.grey128.bytes() == full.grey128.bytes()
    finally:
        greys.close_and_delete()
    assert replace(first, grey128=full.grey128) == full
    assert second == bare
    assert extracts == {photo: extract}
    assert same_videos == same
    assert ScanConfig(sources={}, output_path=tmp_path / "x", **settings) == config


def test_it_says_when_videos_were_not_compared(tmp_path, capfd, monkeypatch):
    """"0 pairs" would read as "the new grouping changes nothing here"."""
    library = tmp_path / "library"
    library.mkdir()
    for name in ("a.mp4", "b.mp4"):
        (library / name).write_bytes(name.encode() * 99)
    request = tmp_path / "scan.json"
    request.write_text(json.dumps({"sources": {"x": str(library)}}), encoding="utf-8")
    monkeypatch.setattr(tool, "VideoLookCache", lambda: None)
    monkeypatch.setattr("infrastructure.video_reader._resolve_media_tool", lambda name: None)

    def said(*command: object) -> str:
        assert _run(*command) == 0
        return capfd.readouterr().out

    export = ("export", "--request", request, "--facts", tmp_path / "facts", "--out", tmp_path / "1")
    assert "NOT compared" in said(*export)
    replay = ("replay", "--facts", tmp_path / "facts")
    assert "NOT compared" in said(*replay, "--out", tmp_path / "2")
    assert "NOT compared" in said(*replay, "--read-videos", "--out", tmp_path / "3")
    monkeypatch.setattr("infrastructure.video_reader._resolve_media_tool", lambda name: "no-such-program")
    assert "NOT compared: 2" in said(*replay, "--read-videos", "--out", tmp_path / "4")


def test_the_pairs_of_videos_in_the_facts_are_grouped(tmp_path):
    """Left out, a replay would show no change where the real scan makes groups."""
    films = [
        HashResult(FileRecord(Path(name), "src", "mp4", size=9), name, None, datetime(2024, 1, 1))
        for name in ("one.mp4", "two.mp4", "another.mp4")
    ]
    config = ScanConfig(sources={}, output_path=tmp_path / "x")
    tool.write_facts(tmp_path / "facts", config, films, {}, SameVideos([("one.mp4", "two.mp4")], 0))
    assert _run("replay", "--facts", tmp_path / "facts", "--out", tmp_path / "list") == 0
    groups = {name: row["group_id"] for name, row in _rows(tmp_path / "list").items()}
    assert groups["one.mp4"] == groups["two.mp4"] is not None
    assert groups["another.mp4"] is None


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


def test_what_changes_no_fact_asks_for_no_new_export():
    """Real failure mode: facts take hours to make, and every file made before was refused
    for a setting that only words the log."""
    shape = tool._shape()
    settings = shape["settings"]
    assert not {"locale", "read_every_file"} & set(settings)
    assert "stamp" not in shape["fields"]["FileRecord"]
    assert "threshold" in settings


def test_nothing_is_overwritten(scanned, tmp_path):
    mine = tmp_path / "my list.sqlite"
    shutil.copy(scanned / "scan.sqlite", mine)
    beside = tmp_path / "free.part"
    beside.write_text("mine")
    before = mine.read_bytes()
    request, facts = scanned / "scan.json", scanned / "facts.sqlite"
    assert _run("replay", "--facts", facts, "--out", mine) == 2
    assert _run("export", "--request", request, "--facts", mine, "--out", tmp_path / "a.sqlite") == 2
    assert _run("export", "--request", request, "--facts", tmp_path / "free", "--out", tmp_path / "a.sqlite") == 2
    assert _run("export", "--request", request, "--facts", tmp_path / "one", "--out", tmp_path / "one") == 2
    assert _run("export", "--request", request, "--facts", tmp_path / "L.tmp.sqlite", "--out", tmp_path / "L") == 2
    assert mine.read_bytes() == before and beside.read_text() == "mine"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["free.part", "my list.sqlite"]


def test_nothing_is_written_into_a_checkout(scanned, tmp_path):
    """Any checkout: the script is run from two."""
    (tmp_path / "other" / "docs").mkdir(parents=True)
    (tmp_path / "other" / ".git").write_text("gitdir: elsewhere")
    inside = tmp_path / "other" / "docs" / "F"
    assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", inside) == 2
    assert _run("export", "--request", scanned / "scan.json", "--facts", inside, "--out", tmp_path / "a") == 2
    assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", tool.REPO / "again.sqlite") == 2
    assert not inside.exists() and not (tool.REPO / "again.sqlite").exists()


@pytest.mark.parametrize("command", [
    ["compare", "secret/family", "list.sqlite", "b.sqlite"],
    ["replay", "--facts", "secret.sqlite", "--out", "secret/out.sqlite"],
    ["compare", "secret.sqlite", "secret.sqlite"],
    ["export", "--request", "secret.json", "--facts", "secret.f", "--out", "secret.o"],
], ids=["a path without quotes", "no such folder", "no such file", "no such request"])
def test_an_error_names_no_file(tmp_path, capfd, monkeypatch, command):
    monkeypatch.chdir(tmp_path)
    assert _run(*command) == 2
    said = capfd.readouterr()
    assert "ERROR" in said.out and "secret" not in said.out + said.err


def test_an_unexpected_error_names_no_file(scanned, tmp_path, capfd, monkeypatch):
    def full(*args: object, **options: object) -> None:
        raise OSError(28, "No space left on device", "secret.sqlite")

    monkeypatch.setattr(tool, "decide_and_write", full)
    assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", tmp_path / "a.sqlite") == 2
    said = capfd.readouterr()
    assert "OSError" in said.out and "secret" not in said.out + said.err


def test_ctrl_c_stops_the_run_and_writes_no_list(scanned, tmp_path, capfd, monkeypatch):
    """It must reach the scan itself: a scan of a network drive would go on for hours."""
    real = tool.read_facts

    def pressed(*args: object) -> tuple:
        signal.raise_signal(signal.SIGINT)
        return real(*args)

    monkeypatch.setattr(tool, "read_facts", pressed)
    before = signal.getsignal(signal.SIGINT)
    assert _run("replay", "--facts", scanned / "facts.sqlite", "--out", tmp_path / "a.sqlite") == 2
    assert capfd.readouterr().out == "Stopped.\n"
    assert not (tmp_path / "a.sqlite").exists()
    assert signal.getsignal(signal.SIGINT) is before


@pytest.mark.parametrize(("change", "number"), [
    ("UPDATE migration_manifest SET group_id = NULL, user_decision = '' WHERE source_path LIKE '%dots copy.jpg'",
     "1 split"),
    ("UPDATE migration_manifest SET user_decision = 'delete' WHERE source_path LIKE '%two.jpg'",
     "Delete marks: 2 -> 3 (1 added"),
    ("UPDATE migration_manifest SET match_confidence = 'high', action = 'EXACT' WHERE source_path LIKE '%two.jpg'",
     "Keep best would mark: 2 -> 3 (1 added"),
    ("DELETE FROM migration_manifest WHERE source_path LIKE '%much later.jpg'", "1 missing"),
], ids=["a group is split", "a mark is added", "Keep best would mark more", "a file is missing"])
def test_compare_refuses_what_the_owner_does_not_allow(scanned, tmp_path, capfd, change, number):
    after = _changed(scanned / "scan.sqlite", tmp_path / "after.sqlite", change)
    assert _run("compare", scanned / "scan.sqlite", after) == 1
    assert number in capfd.readouterr().out


def test_compare_refuses_other_files_and_groups_with_nothing_left(scanned, tmp_path):
    less = _changed(scanned / "scan.sqlite", tmp_path / "less.sqlite",
                    "DELETE FROM migration_manifest WHERE source_path LIKE '%much later.jpg'")
    assert _run("compare", less, scanned / "scan.sqlite") == 1
    gone = _changed(scanned / "scan.sqlite", tmp_path / "gone.sqlite",
                    "UPDATE migration_manifest SET user_decision = 'delete' WHERE group_id IS NOT NULL")
    assert _run("compare", gone, gone) == 1
    empty = _changed(scanned / "scan.sqlite", tmp_path / "empty.sqlite", "DELETE FROM migration_manifest")
    assert _run("compare", empty, empty) == 2
    assert _run("compare", empty, empty, "--same") == 2


def test_a_list_open_in_the_app_is_not_judged_and_not_touched(scanned, tmp_path, capfd):
    """Its latest changes lie in a file beside it, also beside the target of a link."""
    mine = tmp_path / "list.sqlite"
    shutil.copy(scanned / "scan.sqlite", mine)
    with contextlib.closing(sqlite3.connect(mine)) as app:
        app.execute("PRAGMA journal_mode = WAL")
        app.execute("UPDATE migration_manifest SET user_decision = 'delete'")
        app.commit()
        assert _run("compare", scanned / "scan.sqlite", mine) == 2
        assert "close the app" in capfd.readouterr().out
        if os.name != "nt":  # a link needs special rights there
            (tmp_path / "link").symlink_to(mine)
            assert _run("compare", scanned / "scan.sqlite", tmp_path / "link") == 2
    closed = tmp_path / "closed.sqlite"
    shutil.copy(scanned / "scan.sqlite", closed)
    assert _run("compare", closed, closed, "--same") == 0
    assert not list(tmp_path.glob("closed.sqlite-*"))


def test_compare_lets_groups_grow_but_not_when_asked_for_the_same(scanned, tmp_path):
    scan = scanned / "scan.sqlite"
    # The two groups with nothing to mark become one, as a moved camera would join them.
    apart = _changed(scan, tmp_path / "apart.sqlite", "UPDATE migration_manifest SET action = '',"
                     " user_decision = '', match_confidence = NULL")
    grown = _changed(apart, tmp_path / "grown.sqlite",
                     "UPDATE migration_manifest SET group_id = 'one' WHERE group_id IS NOT NULL")
    assert _run("compare", apart, grown) == 0
    assert _run("compare", apart, grown, "--same") == 1
    scored = _changed(scan, tmp_path / "scored.sqlite", "UPDATE migration_manifest SET score = 0.123"
                      " WHERE source_path LIKE '%tiny.jpg'")
    assert _run("compare", scan, scored, "--same") == 1
