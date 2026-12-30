"""The simple cleanup reads only what it needs of a list. What it finds must be what the whole
records of the list say, and the first answer must add up to the whole one."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
import json
import os
from pathlib import Path
from random import Random
import sqlite3
import threading

import pytest

from core.app_service import cleaning
from core.models import PhotoRecord
from infrastructure import copies_facts, deleted_places
from infrastructure.copies_facts import SAME_FILE, SAME_PHOTO, SMALLER, Copy
from infrastructure.deleted_places import AWAY, BIN, DriveBin
from infrastructure.list_settings import DEFAULT_GROUPING
from infrastructure.manifest_repository import ManifestRepository
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest
from scanner.media import is_video

WHOLE = 2_000


@pytest.fixture(autouse=True)
def disks(monkeypatch) -> None:
    """Every letter is a disk of this computer, and answers in time however busy that is."""
    monkeypatch.setattr(deleted_places, "is_fixed", lambda drive: True)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN))
    monkeypatch.setattr(deleted_places, "_AT_ONCE_S", 60.0)
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 60.0)
    monkeypatch.setattr(deleted_places, "_last_said", {})


# ----------------------------------------------- what the whole records of a list say


def by_whole_records(list_path: str) -> list[tuple]:
    """The pairs by the rules of docs/behaviour/rules.md (R-CLEAN-2, R-REVIEW-7), said again in
    the plainest way, from the records that the full view shows."""
    records = {record.file_path: record for record in ManifestRepository().load(list_path, DEFAULT_GROUPING)}
    refused = (copies_facts.read_cleared(list_path) or {}).get("refused", [])
    kept = copies_facts.read_kept(list_path)
    proven = {
        path: copy for path, copy in copies_facts.read_copies(list_path).items()
        if copy.is_marked and path not in refused
    }
    marked = {path for path, record in records.items() if record.user_decision == "delete" and not record.is_locked}
    going = marked & proven.keys()
    pairs = _pairs(records, proven, kept, marked, going)
    leaving = {path for path, _, _, is_kept in pairs if not is_kept}
    with sqlite3.connect(list_path) as conn:
        rows = conn.execute("SELECT source_path, content_identifier, outcome FROM migration_manifest").fetchall()
    live = {(path, (one, os.path.dirname(path))) for path, one, outcome in rows if one and outcome != "deleted"}
    alone = {
        clip for clip, capture in live if clip in leaving and is_video(clip)
        and any(one == capture and photo not in leaving and not is_video(photo) for photo, one in live)
    }
    pairs = _pairs(records, proven, kept, marked, going - alone)
    captures = defaultdict(list)
    for pair in pairs:
        if one := records[pair[0]].content_identifier:
            captures[one, os.path.dirname(pair[0]), pair[3]].append(pair)
    clips_of = {}
    for together in captures.values():
        clips = [pair for pair in together if is_video(pair[0])]
        if photos := [pair for pair in together if not is_video(pair[0])]:
            clips_of |= {photos[0][0]: clips} | {clip[0]: None for clip in clips}
    return [(*pair, clips_of.get(pair[0], [])) for pair in pairs if clips_of.get(pair[0], []) is not None]


def _pairs(records, proven, kept, marked, going) -> list[tuple]:
    pairs = []
    for path in proven:
        if path not in records or not (path in going or path in kept):
            continue
        steps, at = [proven[path].why], proven[path].of
        while at in going and len(steps) <= len(proven):  # more steps than copies: they go round
            steps.append(proven[at].why)
            at = proven[at].of
        if at in records and at not in marked:
            why = max(steps, key=(SAME_FILE, SAME_PHOTO, SMALLER).index)
            pairs.append((path, at, why, path in kept))
    return pairs


def found(list_path: str) -> list[tuple]:
    def plain(pair: cleaning.Pair) -> tuple:
        return pair.copy.file_path, pair.stays.file_path, pair.why, pair.is_kept

    return [(*plain(pair), [plain(clip) for clip in pair.clips]) for pair in cleaning.find(list_path)[0]]


# ------------------------------------------------------------------------ the lists


def a_list(folder: Path, random: Random) -> str:
    """A small list with everything that can be said about a file, by chance."""
    out = folder / f"{random.random()}.sqlite"
    names = [
        f"{place}/{stem}.{kind}"
        for place in ("a", "b", "a/#recycle", "b/#recycled") for stem in range(5) for kind in ("jpg", "heic", "mov")
        if random.random() < (0.1 if "#" in place else 0.2 if kind == "heic" else 0.8)
    ]
    paths = [str(folder / name) for name in names]
    rows = [
        ManifestRow(
            source_path=path, source_label="s", action=random.choice(["", "EXACT", "REVIEW_DUPLICATE"]),
            source_hash=str(at), phash=None, hamming_distance=None, duplicate_of=None, reason="",
            group_id=random.choice([*"ggggggghh", None, f"alone {at}"]), file_size_bytes=random.randrange(99),
            mtime="2024-01-02T03:04:05", creation_date="2024-01-02T03:04:05",
            match_confidence=random.choice([None, "low", "high"]),
            content_identifier=f"live {Path(path).stem}" if random.random() < 0.9 else None,
        )
        for at, path in enumerate(paths)
    ]
    copies = [
        Copy(path, random.choice(paths[:3]) if random.random() < 0.8 else random.choice([*paths, "not in the list"]),
             random.choice([SAME_FILE, SAME_PHOTO, SMALLER]), is_marked=random.random() < 0.9)
        for at, path in enumerate(paths) if random.random() < (0.3 if at < 3 else 0.9)
    ]
    marked = {copy.path for copy in copies if random.random() < 0.9} | {path for path in paths if random.random() < 0.1}
    write_manifest(rows, out, keepers=set(), non_keepers_for_delete=marked, copies=copies, folders=[str(folder)])
    with sqlite3.connect(out) as conn:
        for sql, share in (
            ("is_locked = 1", 0.1), ("user_decision = 'ignore'", 0.05), ("user_decision = ''", 0.1),
            ("outcome = 'deleted'", 0.05), ("outcome = 'ignored'", 0.05), ("is_locked = 'yes'", 0.05),
        ):
            some = [(path,) for path in paths if random.random() < share]
            conn.executemany(f"UPDATE migration_manifest SET {sql} WHERE source_path = ?", some)
        if random.random() < 0.1:  # a damaged list
            conn.execute(
                "INSERT INTO migration_manifest (source_path, source_label, action, group_id, user_decision, creation_date) "
                "SELECT source_path, 's', '', 'g', 'delete', creation_date FROM migration_manifest LIMIT 3"
            )
    conn.close()
    copies_facts.write_kept(str(out), [path for path in paths if random.random() < 0.1], True)
    copies_facts.write_cleared(str(out), {"refused": [path for path in paths if random.random() < 0.05], "left": {}})
    return str(out)


def test_the_quick_way_finds_what_the_whole_records_say(tmp_path):
    """Catches: a file is offered that a lock, "keep this one too", a refusal or the photo of
    its clip holds back, or a chain of copies ends at another file."""
    random = Random(7)
    seen: Counter[str] = Counter()
    for _ in range(120):
        one = a_list(tmp_path, random)
        quick = found(one)
        assert quick == by_whole_records(one)
        seen.update(
            pairs=len(quick), kept=sum(pair[3] for pair in quick), clips=sum(len(pair[4]) for pair in quick),
            chains=sum(copies_facts.read_copies(one)[pair[0]].of != pair[1] for pair in quick),
        )
    assert min(seen[kind] for kind in ("pairs", "kept", "clips", "chains")) > 10, "the lists hold each case"


# ----------------------------------------------------------- the first answer and the whole


@pytest.fixture(scope="module")
def large(tmp_path_factory) -> str:
    """Pairs of three kinds on three drives; each fifth is a Live Photo with its clip."""
    folder = tmp_path_factory.mktemp("large")
    rows, copies = [], []
    for at in range(WHOLE):
        why = SAME_FILE if at % 9 else (SAME_PHOTO if at % 2 else SMALLER)
        live = f"live {at}" if at % 5 == 0 else None
        kinds = ("jpg", "mov") if live else (("jpg", "mp4")[at % 7 == 0],)
        for kind in kinds:
            stays, copy = (f"{'DEF'[at % 3]}:/{side}/{at}.{kind}" for side in ("one", "two"))
            copies.append(Copy(copy, stays, why))
            rows += [
                ManifestRow(source_path=path, source_label="s", action="EXACT" if path == copy else "", source_hash="x",
                            phash=None, hamming_distance=None, duplicate_of=None, reason="", group_id=stays,
                            file_size_bytes=100 + at, content_identifier=live,
                            mtime="2024-01-02T03:04:05", creation_date="2024-01-02T03:04:05")
                for path in (stays, copy)
            ]
    out = folder / "list.sqlite"
    write_manifest(rows, out, keepers=set(), non_keepers_for_delete={copy.path for copy in copies},
                   copies=copies, folders=[str(folder)])
    copies_facts.write_kept(str(out), [copy.path for copy in copies[::50]], True)
    return str(out)


def _sums(answer: dict) -> dict:
    """What the window adds up: the pairs it has, and the sums of the rest."""
    kinds: Counter[tuple[str, str]] = Counter()
    others: Counter[str] = Counter()
    for pair in answer["pairs"]:
        files = 1 + len(pair["clips"])
        if pair["kept"]:
            others["kept"] += files
            continue
        kinds[pair["why"], "files"] += files
        kinds[pair["why"], "bytes"] += pair["copy"]["bytes"] + sum(pair["clips"])
        others["videos"] += len(pair["clips"]) + pair["copy"]["video"]
    for why, sums in (answer["rest"] or {"kinds": {}})["kinds"].items():
        kinds.update({(why, name): number for name, number in sums.items()})
    if answer["rest"]:
        others.update({name: answer["rest"][name] for name in ("kept", "videos")})
    return {**kinds, **others}


def _without_pairs(answer: dict) -> dict:
    return {key: value for key, value in answer.items() if key not in ("pairs", "examples", "rest", "folders")}


def test_the_first_answer_adds_up_to_the_whole_one(large, monkeypatch):
    """Catches: the first screen shows other numbers than the page has a second later."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 1500) if drive == "E:" else DriveBin(BIN))
    first, whole = (cleaning.overview(large, part) for part in ("first", "all"))
    assert whole["rest"] is None and whole["too_large"] > 0
    assert 0 < len(whole["pairs"]) < WHOLE, "what is larger than the bin of E: is in neither"
    assert len(first["pairs"]) < 20
    assert _sums(first) == _sums(whole)
    assert _without_pairs(first) == _without_pairs(whole)
    for answer in (first, whole):
        files = [pair[side]["path"] for pair in answer["pairs"] for side in ("copy", "stays")]
        assert [str(Path(folder)) for folder in answer["folders"]] == sorted({str(Path(file).parent) for file in files}), "the page may show just these"
    assert whole == cleaning.overview(large, "question")


def test_the_first_examples_are_those_of_the_whole_list(large):
    """Catches: the pictures change under the eyes of the user when the rest arrives."""
    first, whole = (cleaning.overview(large, part) for part in ("first", "all"))
    assert sorted(whole["examples"]) == list(range(len(whole["pairs"])))
    in_order = [whole["pairs"][at] for at in whole["examples"]]
    shown = [first["pairs"][at] for at in first["examples"]]
    assert shown[:12] == [pair for pair in in_order if not pair["kept"]][:12]
    kinds = {pair["why"] for pair in in_order}
    assert {pair["why"] for pair in shown} == kinds, "the first page shows one of each kind"
    assert all(Counter(pair["why"] for pair in in_order[page : page + 6]) >= Counter({SAME_FILE: 1}) for page in (0, 6))


@pytest.fixture
def awake():
    """Set once the drive that sleeps in a test may answer; at the latest when the test is over."""
    event = threading.Event()
    yield event
    event.set()


def test_the_first_answer_does_not_wait_for_a_drive_that_sleeps(large, monkeypatch, awake):
    """Catches: with a NAS that sleeps the page stays empty for three seconds. The question
    before the clearing waits: it has to say whether files can come back from there."""
    asked = []

    def bin_of(drive: str) -> DriveBin:
        asked.append(drive)
        if drive == "F:":
            awake.wait()
        return DriveBin(BIN)

    monkeypatch.setattr(deleted_places.sys, "platform", "win32")
    monkeypatch.setattr(deleted_places, "is_fixed", lambda drive: drive != "F:")
    monkeypatch.setattr(deleted_places, "drive_bin", bin_of)
    for part in ("first", "all"):
        found = cleaning.overview(large, part)
        assert found["drives"].keys() == {"D:", "E:"}, "nothing is said of the one that sleeps"
        assert (found["too_large"], found["is_disk_late"]) == (0, False), "only the bin of a disk has a size"
    assert "F:" not in asked
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.05)
    found = cleaning.overview(large, "question")
    assert found["drives"]["F:"] == {"kind": AWAY, "size": None}
    assert (found["too_large"], found["is_disk_late"]) == (0, False), "no number waits for a NAS"


def test_the_first_answer_does_not_say_what_a_slow_disk_has_not_said_yet(large, monkeypatch, awake):
    """Catches: the page says that no copy is too large for the bin, and a moment later some are.
    The question waits longer, but must not guess either."""
    def bin_of(drive: str) -> DriveBin:
        if drive == "E:":
            awake.wait()
        return DriveBin(BIN, 1500)

    monkeypatch.setattr(deleted_places, "drive_bin", bin_of)
    with monkeypatch.context() as hasty:
        hasty.setattr(deleted_places, "_AT_ONCE_S", 0.05)
        hasty.setattr(deleted_places, "_PATIENCE_S", 0.05)
        for part in ("first", "all", "question"):
            found = cleaning.overview(large, part)
            assert (found["too_large"], found["is_disk_late"]) == (None, True)
            assert found["drives"]["E:"] == {"kind": "away", "size": None}
    awake.set()
    first, asked = (cleaning.overview(large, part)["too_large"] for part in ("first", "question"))
    assert first == asked > 0


def test_what_a_disk_has_said_once_is_not_forgotten_when_it_is_slow_later(large, monkeypatch, awake):
    """Catches: the number of files that can go jumps up and down again each time the user comes
    back to the window. Nothing can go from there all the same before the disk answers again."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 1500))
    known = cleaning.overview(large, "question")
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: awake.wait() and DriveBin(BIN, 1500))
    monkeypatch.setattr(deleted_places, "_AT_ONCE_S", 0.05)
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.05)
    for part in ("first", "all", "question"):
        now = cleaning.overview(large, part)
        assert (now["too_large"], _sums(now)) == (known["too_large"], _sums(known))
        assert {found["kind"] for found in now["drives"].values()} == {"away"}
        assert now["is_disk_late"], "what it said may be old, so the page says that the numbers may change"
    assert not known["is_disk_late"]


def test_the_list_is_read_at_one_moment(large, monkeypatch):
    """Catches: another window changes the list between two of the questions to it, and a pair is
    made of what it said before and what it says after that."""
    pairs = cleaning.find(large)[0]
    listed_files = cleaning.listed_files

    def change(sql: str) -> None:
        with closing(sqlite3.connect(large)) as other, other:
            other.execute(sql)

    def files_after_a_change(conn):
        change("UPDATE migration_manifest SET is_locked = 1")
        return listed_files(conn)

    monkeypatch.setattr(cleaning, "listed_files", files_after_a_change)
    try:
        assert cleaning.find(large)[0] == pairs
        assert [pair for pair in cleaning.find(large)[0] if not pair.is_kept] == [], "and now it shows"
    finally:
        change("UPDATE migration_manifest SET is_locked = 0")


@pytest.mark.parametrize("lock", ["'yes'", "'locked by hand'", "0.5", "-1"])
def test_whatever_stands_for_a_lock_holds(large, lock):
    """Catches: a list that another program has written to says "yes" in place of 1, and the
    locked file is offered."""
    copy = next(pair.copy.file_path for pair in cleaning.find(large)[0] if not pair.is_kept)
    with closing(sqlite3.connect(large)) as conn, conn:
        conn.execute(f"UPDATE migration_manifest SET is_locked = {lock} WHERE source_path = ?", (copy,))
    try:
        assert copy not in {pair.copy.file_path for pair in cleaning.find(large)[0]}
    finally:
        with closing(sqlite3.connect(large)) as conn, conn:
            conn.execute("UPDATE migration_manifest SET is_locked = 0")


def test_the_first_answer_reads_and_sends_only_what_the_page_shows(large, monkeypatch):
    """Catches: the page of a list with 40,000 files comes after 1.5 seconds, because whole
    records are made of all its files, or all pairs are sent."""
    made = []
    whole_record = PhotoRecord.__init__
    monkeypatch.setattr(PhotoRecord, "__init__", lambda self, *a, **k: made.append(self) or whole_record(self, *a, **k))
    first, whole = (len(json.dumps(cleaning.overview(large, part))) for part in ("first", "all"))
    assert not made
    assert first < 20_000 < whole
    list(ManifestRepository().load(large, DEFAULT_GROUPING))
    assert made, "the full view makes them, so they would have been counted"


def test_what_another_window_changes_shows_at_once(large):
    """Catches: numbers of a moment ago, from a list that was kept in memory."""
    before = cleaning.overview(large, "first")
    copy = before["pairs"][0]["copy"]["path"]
    conn = sqlite3.connect(large)  # as another program does; it stays open, so all is in the -wal file
    try:
        conn.execute("UPDATE migration_manifest SET is_locked = 1 WHERE source_path = ?", (copy,))
        conn.commit()
        after = cleaning.overview(large, "first")
        assert copy not in [pair["copy"]["path"] for pair in after["pairs"]]
        assert _sums(after) != _sums(before)
    finally:
        conn.execute("UPDATE migration_manifest SET is_locked = 0")
        conn.commit()
        conn.close()
