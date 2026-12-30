"""Web scenario s93 — two files of one recording in the list: near, and never marked.

WEB-ONLY. There is no Qt driver: the desktop client was removed in #646. Which videos
show one recording is pinned at layer 1 (tests/test_video_look.py,
tests/test_dedup_same_video.py), and reading them by the real ffmpeg at layer 2
(tests/integration/test_video_reader_integration.py). What only a live run settles is
what the user meets then: how the row reads, and what "Keep best" does to it.

Fixture: three small files and a list, written here with the grouping and scoring of a
scan. The files hold no video, because the job that runs the scenarios has no ffmpeg:
``film.mov``, a byte copy of it, and ``a small film.mp4``, the same recording converted
some weeks later, which is the date it has.

  1. All three are one group. The converted file has the "near" badge, without a number,
     and its tooltip says why it is there. The byte copy has the "identical" badge.
  2. The group needs a look, and is not one of the similar photos of different moments. In
     the stricter way of grouping it is the same group with the same question.
  3. "Keep best · delete rest" marks the byte copy alone: the converted file may be the
     only one of its kind.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import expect

from qa.web._invariants import open_manifest_via_picker
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    MAIN_GROUPING_BUTTON,
    MAIN_GROUPING_LOOK_ALIKES,
    MAIN_GROUPING_PANEL,
    MAIN_STATUS_NEEDS_LOOK,
    MAIN_STATUS_SIMILAR,
    group_keep_best_testid,
    row_file_testid,
)
from scanner.dedup import VIDEO_JOIN_REASON, HashResult, classify
from scanner.manifest import write_manifest
from scanner.scoring import apply_scoring_to_rows
from scanner.walker import FileRecord

# The converted file is first by name, so only its size makes the other one the Ref.
_FILES = {"film.mov": "original", "film2.mov": "original", "a small film.mp4": "small"}


def _make_list(folder: Path, db_path: Path) -> None:
    files = []
    for name, content in _FILES.items():
        path = folder / name
        path.write_bytes(content.encode() * 999)
        when = datetime(2026, 4, 1, 10) + timedelta(days=40, seconds=77) * (content == "small")
        files.append(HashResult(FileRecord(path, "A", path.suffix[1:]), content, None, when))
    same = [(str(folder / "film.mov"), str(folder / "a small film.mp4"))]
    rows = classify(files, source_priority={"A": 0}, same_videos=same)
    for row in rows:
        row.file_size_bytes = Path(row.source_path).stat().st_size
    apply_scoring_to_rows(rows, {})
    write_manifest(rows, db_path)


def _marked(db_path: Path) -> list[str]:
    with closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
        rows = conn.execute("SELECT source_path FROM migration_manifest WHERE user_decision = 'delete'")
        return sorted(Path(path).name for (path,) in rows)


def run(*, base_url: str) -> None:
    """Open the list, read the badges, press "Keep best"."""
    tmpdir = tempfile.mkdtemp(prefix="qa_s93_")
    try:
        db_path = Path(tmpdir) / "list.db"
        _make_list(Path(tmpdir), db_path)
        with PWContext(base_url=base_url) as ctx:
            page = ctx.new_page()
            page.goto("/")
            open_manifest_via_picker(page, os.fspath(db_path), timeout=30_000)

            def badge(name: str):
                return page.get_by_test_id(row_file_testid("1", name)).locator("[data-sim-state]")

            states = {name: badge(name).get_attribute("data-sim-state") for name in _FILES}
            print(f"probe_status: s93 badges = {states}")
            assert states["a small film.mp4"] == "near", states
            assert sorted(states.values()) == ["identical", "near", "ref"], states
            expect(badge("a small film.mp4")).not_to_contain_text("%")
            why = badge("a small film.mp4").locator("xpath=ancestor-or-self::*[@title][1]")
            expect(why).to_have_attribute("title", re.compile(VIDEO_JOIN_REASON))

            expect(page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK)).to_contain_text("1")
            expect(page.get_by_test_id(MAIN_STATUS_SIMILAR)).to_contain_text("0")
            page.get_by_test_id(MAIN_GROUPING_BUTTON).click()
            with page.expect_response(lambda r: "/api/grouping" in r.url and r.request.method == "POST"):
                page.get_by_test_id(MAIN_GROUPING_LOOK_ALIKES).click()
            expect(page.get_by_test_id(MAIN_GROUPING_PANEL)).to_have_count(0)
            assert {name: badge(name).get_attribute("data-sim-state") for name in _FILES} == states
            expect(page.get_by_test_id(MAIN_STATUS_NEEDS_LOOK)).to_contain_text("1")
            print("probe_status: s93 the stricter way = the same group, and it needs a look")

            with page.expect_response(lambda r: "/api/action/decide-group" in r.url) as answer:
                page.get_by_test_id(group_keep_best_testid("1")).click()
            assert answer.value.ok, answer.value.text()
            marked = _marked(db_path)
            print(f"probe_status: s93 after Keep best = {marked}")
            assert marked == ["film2.mov"], marked
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
