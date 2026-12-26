"""Group and mark a scanned library again without reading its photos.

A scan spends its time on reading files; a change to the rules only touches what
follows. ``export`` runs one real scan and keeps what it learned about every file.
``replay`` runs the second half of the scan on that, with the code of the checkout
this script lies in. ``compare`` says what differs between two lists.

    python scripts/scan_replay.py export  --request scan.json --facts F --out scan.sqlite
    python scripts/scan_replay.py replay  --facts F --out before.sqlite   # on master
    python scripts/scan_replay.py replay  --facts F --out after.sqlite    # on the branch
    python scripts/scan_replay.py compare before.sqlite after.sqlite

``scan.json`` is the body of ``POST /api/scan``; a setting it does not name has the
app's default, not the value in ``settings.json``. ``compare --same`` also fails on
the smallest difference: use it for "a replay is the scan" and for a change that must
not change any result. Run ``compare`` from master, so a branch cannot judge itself.

The facts file and the lists hold real paths and recognisable small pictures. They
must stay on the owner's computer, so this script refuses to write them into any
checkout. What it prints holds no path and no file name, errors included.

A replay sees a change in grouping, scoring and marking (``decide_and_write`` in
``core/app_service/scan_runner.py``). It does not see one in reading, hashing or
EXIF: that needs a new export. Which videos show one recording is part of the facts;
``replay --read-videos`` finds it again, also for facts from before that comparison
(ffmpeg reads the videos, no photo is opened). Two things are left out because they need the photos:
the ``similarity`` number, and the hint on a small copy, which ``compare`` counts
apart. Neither marks a file.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import os
import signal
import sqlite3
import sys
import time
import traceback
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NoReturn
from urllib.parse import quote

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from loguru import logger  # noqa: E402

from app.web.models import WebScanRequest  # noqa: E402
from core.app_service.cancel_token import _CancelToken  # noqa: E402
from core.app_service.dtos import ScanConfig  # noqa: E402
from core.app_service.scan_runner import compare_videos, decide_and_write, run_pipeline  # noqa: E402
from core.app_service.small_copy_pass import REASON as SMALL_COPY_REASON  # noqa: E402
from core.app_service.video_pass import SameVideos  # noqa: E402
from core.services.auto_select import best_copy_plan  # noqa: E402
from core.services.auto_select_rules import RuleToggles  # noqa: E402
from infrastructure.video_look_cache import VideoLookCache  # noqa: E402
from scanner.dedup import GROUPING_STRATEGY_VERSION, HashResult  # noqa: E402
from scanner.facts import Fingerprint  # noqa: E402
from scanner.grey_store import GreySigStore, StoredGreySig  # noqa: E402
from scanner.hasher import HASH_RECIPE_VERSION  # noqa: E402
from scanner.media_extract import MediaExtract  # noqa: E402
from scanner.thumb_store import ThumbStore  # noqa: E402
from scanner.walker import FileRecord  # noqa: E402

FORMAT = 1
# What a scan's second half reads from its settings.
_SETTINGS = (
    "threshold", "mean_color_threshold", "dhash_threshold", "source_priority",
    "auto_select_enabled", "auto_select_aggressive_delete", "auto_select_confirm_below",
    "auto_select_rules", "burst_grouping",
)
_CLASSES = {c.__name__: c for c in (HashResult, FileRecord, MediaExtract, RuleToggles)}
# Pictures are kept as they are, beside the text; a thumbnail is not kept.
_APART = {"rgb32": None, "grey128": None, "thumb": None}


class ReplayError(Exception):
    """Something the person can put right. Its text names no path."""


# --- The facts file ---------------------------------------------------------------


def _plain(value: object) -> object:
    """``value`` as JSON can hold it; everything but text, numbers and lists is named."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, datetime):
        return {"datetime": value.isoformat()}
    if isinstance(value, Path):
        return {"path": str(value)}
    if isinstance(value, bytes):
        return {"bytes": value.hex()}
    if isinstance(value, Fingerprint):
        return {"fingerprint": [_plain(v) for v in value]}
    if isinstance(value, tuple):
        return {"tuple": [_plain(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {type(value).__name__: [_plain(v) for v in sorted(value, key=repr)]}
    if isinstance(value, dict):
        return {"dict": [[_plain(k), _plain(v)] for k, v in value.items()]}
    if type(value) in _CLASSES.values():
        fields = {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
        return {type(value).__name__: fields}
    raise ReplayError(f"a fact of type {type(value).__name__} cannot be kept")


_READ = {
    "datetime": datetime.fromisoformat,
    "path": Path,
    "bytes": bytes.fromhex,
    "fingerprint": lambda v: Fingerprint(*map(_real, v)),
    "tuple": lambda v: tuple(map(_real, v)),
    "set": lambda v: set(map(_real, v)),
    "frozenset": lambda v: frozenset(map(_real, v)),
    "dict": lambda v: {_real(key): _real(value) for key, value in v},
}


def _real(value: object) -> object:
    """The opposite of :func:`_plain`."""
    if isinstance(value, list):
        return [_real(v) for v in value]
    if not isinstance(value, dict):
        return value
    ((kind, content),) = value.items()
    if kind in _CLASSES:
        return _CLASSES[kind](**{name: _real(v) for name, v in content.items()})
    return _READ[kind](content)


def _shape() -> dict:
    """What a facts file must match: a field added since would silently be empty."""
    return {
        "format": FORMAT,
        "hash_recipe": HASH_RECIPE_VERSION,
        "fields": {name: [f.name for f in dataclasses.fields(c)] for name, c in _CLASSES.items()},
        "fingerprint": list(Fingerprint._fields),
        # Every setting, so that one the second half starts to read is noticed.
        "settings": [f.name for f in dataclasses.fields(ScanConfig)],
    }


def write_facts(
    target: Path, config: ScanConfig, results: list[HashResult],
    extracts: dict[Path, MediaExtract], same_videos: SameVideos | None,
) -> None:
    """Keep what the scan learned. ``target`` appears only when it is complete."""
    part = target.with_name(target.name + ".part")
    try:
        with contextlib.closing(sqlite3.connect(part)) as db:
            db.execute("CREATE TABLE about (shape TEXT, grouping TEXT, settings TEXT, files INTEGER)")
            db.execute("CREATE TABLE file (id INTEGER PRIMARY KEY, facts TEXT, extract TEXT,"
                       " rgb32 BLOB, grey128 BLOB)")
            settings = {name: _plain(getattr(config, name)) for name in _SETTINGS}
            db.execute("INSERT INTO about VALUES (?, ?, ?, ?)", (
                json.dumps(_shape()), GROUPING_STRATEGY_VERSION, json.dumps(settings), len(results)))
            db.executemany("INSERT INTO file VALUES (?, ?, ?, ?, ?)", (
                (
                    number,
                    json.dumps(_plain(dataclasses.replace(r, **_APART))),
                    json.dumps(_plain(extracts.get(r.record.path))),
                    r.rgb32,
                    r.grey128.bytes() if r.grey128 is not None else None,
                )
                for number, r in enumerate(results)
            ))
            if same_videos is not None:
                db.execute("CREATE TABLE same_video (one TEXT, two TEXT)")
                db.executemany("INSERT INTO same_video VALUES (?, ?)", same_videos.pairs)
                db.execute("CREATE TABLE unread_videos AS SELECT ? AS count", (same_videos.unread,))
            db.commit()
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


@contextlib.contextmanager
def _reading(path: Path) -> Iterator[sqlite3.Connection]:
    """``path`` read-only, with no file made beside it."""
    path = path.resolve()
    if not path.is_file():
        raise ReplayError("a file to read does not exist")
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ReplayError("a list has changes that are not in its file yet: close the app first")
    name = path.as_posix()
    uri = "file://" + quote(name if name.startswith("/") else "/" + name, safe="/:")
    with contextlib.closing(sqlite3.connect(uri + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        yield db


def read_facts(
    source: Path, greys: GreySigStore
) -> tuple[dict, str, list[HashResult], dict[Path, MediaExtract], SameVideos | None]:
    """The scan's settings, the grouping version that made the file, the facts, and the
    videos of one recording (``None`` when that scan did not compare them).

    The grey pictures go to ``greys``, where a scan has them too."""
    with _reading(source) as db:
        about = db.execute("SELECT * FROM about").fetchone()
        if json.loads(about["shape"]) != _shape():
            raise ReplayError("the facts were kept by a version with another recipe, field or"
                              " setting: export them again. Two versions that differ in this"
                              " cannot be compared on one facts file")
        results, extracts = [], {}
        for row in db.execute("SELECT * FROM file ORDER BY id"):
            result = _real(json.loads(row["facts"]))
            result.rgb32 = row["rgb32"]
            if row["grey128"] is not None:
                result.grey128 = StoredGreySig(greys, greys.put(row["grey128"]))
            results.append(result)
            extract = _real(json.loads(row["extract"]))
            if extract is not None:
                extracts[result.record.path] = extract
        if len(results) != about["files"]:
            raise ReplayError("the facts file is not complete: export it again")
        settings = {name: _real(value) for name, value in json.loads(about["settings"]).items()}
        compared = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'same_video'").fetchone()
        same_videos = SameVideos(
            [tuple(row) for row in db.execute("SELECT * FROM same_video")],
            db.execute("SELECT count FROM unread_videos").fetchone()[0],
        ) if compared else None
        return settings, about["grouping"], results, extracts, same_videos


# --- Scan and replay --------------------------------------------------------------


class _Bus:
    """Hears a scan. Keeps when each step was last heard of, and no text: its log
    lines name files."""

    def __init__(self) -> None:
        self.done = False
        self.steps: dict[str, list[float]] = {}

    def stage(self, stage_name: str, completed: int, total: int, files_per_sec: float) -> None:
        now = time.perf_counter()
        self.steps.setdefault(stage_name, [now, now])[1] = now

    def finished(self, output_path: str) -> None:
        self.done = True

    def log(self, msg: str) -> None: ...
    def failed(self, msg: str) -> None: ...
    def completed_empty(self) -> None: ...
    def hash_pool_measured(self, rates: dict) -> None: ...
    def read_knee_measured(self, summary: dict) -> None: ...


# What writing a list or the facts puts beside it for a while, and removes.
_BESIDE = ("", ".part", ".tmp.sqlite", "-wal", "-shm")


def _new_file(path: Path) -> Path:
    path = path.resolve()
    if any((folder / ".git").exists() for folder in path.parents):
        raise ReplayError("facts and lists hold real paths: write them outside every checkout")
    if not path.parent.is_dir():
        raise ReplayError("the folder of a file to write does not exist")
    if any(path.with_name(path.name + end).exists() for end in _BESIDE):
        raise ReplayError("a file to write, or one named like it with"
                          " .part, .tmp.sqlite, -wal or -shm at the end, exists already;"
                          " nothing is overwritten")
    return path


def _print_videos(same_videos: SameVideos | None) -> None:
    if same_videos is None:
        print("  Videos were NOT compared. Facts from an older version or a scan without ffmpeg"
              " do not say which show one recording; replay --read-videos asks the videos"
              " themselves, and needs ffmpeg.")
        return
    print(f"  Pairs of videos that show one recording: {len(same_videos.pairs):,}")
    if same_videos.unread:
        print(f"  Videos that could not be read and are NOT compared: {same_videos.unread:,}")


def _print_steps(bus: _Bus) -> None:
    for name, (first, last) in bus.steps.items():
        print(f"  {name}: {last - first:.1f} s")


def export(request: Path, facts: Path, out: Path, cancel: _CancelToken) -> int:
    facts, out = _new_file(facts), _new_file(out)
    names = sorted((facts, out), key=lambda path: len(path.name))
    if names[1] in [names[0].with_name(names[0].name + end) for end in _BESIDE]:
        raise ReplayError("the facts and the list need names that differ by more than an ending")
    try:
        body = json.loads(request.read_text(encoding="utf-8-sig")) | {"output_path": str(out)}
        config = WebScanRequest(**body).resolved_with({}).to_config()
    except (OSError, ValueError, TypeError):
        raise ReplayError("the request is not a valid body of POST /api/scan") from None
    bus, kept = _Bus(), []

    def keep(
        results: list[HashResult], extracts: dict[Path, MediaExtract],
        same_videos: SameVideos | None,
    ) -> None:
        write_facts(facts, config, results, extracts, same_videos)
        kept.append((len(results), same_videos))

    run_pipeline(config, cancel, bus, keep_facts=keep, look_cache=VideoLookCache())
    if not (bus.done and kept):
        raise ReplayError("the scan did not finish or found no file")
    count, same_videos = kept[0]
    print(f"Scanned and kept the facts of {count:,} files.")
    _print_videos(same_videos)
    _print_steps(bus)
    return 0


def replay(facts: Path, out: Path, cancel: _CancelToken, read_videos: bool = False) -> int:
    out = _new_file(out)
    greys, thumbs, bus = GreySigStore(), ThumbStore(), _Bus()
    try:
        settings, grouping, results, extracts, same_videos = read_facts(facts, greys)
        config = ScanConfig(sources={}, output_path=out, **settings)
        if read_videos:
            same_videos = compare_videos(results, cancel, bus, VideoLookCache())
        decide_and_write(
            config, cancel, bus, results, extracts, greys, thumbs, read_photos=False,
            same_videos=same_videos.pairs if same_videos else (),
        )
    finally:
        greys.close_and_delete()
        thumbs.close_and_delete()
    if not bus.done:
        raise ReplayError("the replay did not finish")
    print(f"Replayed {len(results):,} files with grouping {GROUPING_STRATEGY_VERSION};"
          f" the facts come from a scan with grouping {grouping}.")
    _print_videos(same_videos)
    _print_steps(bus)
    return 0


# --- Compare ----------------------------------------------------------------------

# Read from the photos, which a replay does not open.
_NOT_COMPARED = frozenset({"similarity"})


def _list(path: Path) -> dict[str, dict]:
    with _reading(path) as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM migration_manifest")]
    by_path = {row["source_path"]: row for row in rows}
    if not rows:
        raise ReplayError("a list is empty")
    if len(by_path) != len(rows):
        raise ReplayError("a list names a file twice")
    return by_path


def _groups(rows: dict[str, dict]) -> list[set[str]]:
    groups: dict[str, set[str]] = defaultdict(set)
    for path, row in rows.items():
        if row["group_id"] is not None:
            groups[row["group_id"]].add(path)
    return list(groups.values())


def _split(before: dict[str, dict], after: dict[str, dict]) -> int:
    """How many groups of ``before`` are no longer inside one group of ``after``."""
    def now(path: str) -> str | None:
        return after[path]["group_id"] if path in after else None

    return sum(
        1 for group in _groups(before) if len(places := {now(p) for p in group}) > 1 or None in places
    )


def _marked(rows: dict[str, dict]) -> set[str]:
    return {path for path, row in rows.items() if row["user_decision"] == "delete"}


def _keep_best(rows: dict[str, dict]) -> set[str]:
    """What "Keep best", pressed on every group, would mark for delete."""
    return {
        path
        for group in _groups(rows)
        for path in best_copy_plan(SimpleNamespace(file_path=p, **rows[p]) for p in group)[1]
    }


def compare(before: Path, after: Path, same: bool = False) -> int:
    """Print what differs, in numbers. Returns 0 when no group is split or fully marked,
    no file is marked that was not, by the scan or by "Keep best", and both lists hold the
    same files; with ``same``, when nothing differs."""
    old_list, new_list = _list(before), _list(after)
    old_groups, new_groups = _groups(old_list), _groups(new_list)
    split = _split(old_list, new_list)
    both = [path for path in old_list if path in new_list]
    missing, extra = len(old_list) - len(both), len(new_list) - len(both)
    old_marks, new_marks = _marked(old_list), _marked(new_list)
    added = len(new_marks - old_marks)
    joined = sum(1 for g in new_groups if len({old_list[p]["group_id"] or p for p in g if p in old_list}) > 1)
    old_best, new_best = _keep_best(old_list), _keep_best(new_list)
    best_added = len(new_best - old_best)
    whole = sum(1 for g in new_groups if g <= new_marks)

    print(f"Files: {len(old_list):,} -> {len(new_list):,} ({missing:,} missing, {extra:,} new)")
    print(f"Groups: {len(old_groups):,} -> {len(new_groups):,}"
          f" ({split:,} split, {joined:,} new or grown)")
    print(f"Files in groups: {sum(map(len, old_groups)):,} -> {sum(map(len, new_groups)):,}")
    print(f"Largest group: {max(map(len, old_groups), default=0):,}"
          f" -> {max(map(len, new_groups), default=0):,}")
    print(f"Delete marks: {len(old_marks):,} -> {len(new_marks):,}"
          f" ({added:,} added, {len(old_marks - new_marks):,} gone)")
    if not (old_marks or new_marks):
        print("  Neither list has a mark, so this says nothing about marks"
              " (was auto_select_aggressive_delete on?)")
    print(f"Keep best would mark: {len(old_best):,} -> {len(new_best):,}"
          f" ({best_added:,} added, {len(old_best - new_best):,} gone)")
    print(f"Groups with every file marked: {whole:,}")

    verdicts = Counter(
        (old_list[p]["action"] or "none", new_list[p]["action"] or "none")
        for p in both if old_list[p]["action"] != new_list[p]["action"]
    )
    for (old, new), count in sorted(verdicts.items()):
        print(f"Verdict {old} -> {new}: {count:,}")

    old_columns = set(next(iter(old_list.values()), ()))
    new_columns = set(next(iter(new_list.values()), ()))
    other_columns = old_columns ^ new_columns
    differs: Counter[str] = Counter()
    hints = 0
    for path in both:
        old, new = old_list[path], new_list[path]
        for column in (old_columns & new_columns) - _NOT_COMPARED:
            if old[column] == new[column]:
                continue
            if column == "reason" and SMALL_COPY_REASON in (old[column], new[column]):
                hints += 1
            else:
                differs[column] += 1
    for column, count in sorted(differs.items()):
        print(f"Column {column}: {count:,} files differ")
    if other_columns:
        print(f"Columns only in one list: {', '.join(sorted(other_columns))}")
    print(f"Not compared: similarity, and the small-copy hint of {hints:,} files")

    if same:
        good = not (missing or extra or differs or other_columns)
        print("RESULT: the same" if good else "RESULT: NOT the same")
    else:
        against = [text for count, text in (
            (split, "a group is split"),
            (whole, "a group is fully marked"),
            (added, "the scan marks a file it did not mark"),
            (missing or extra, "the lists hold different files"),
            (best_added, "Keep best would mark a file it did not mark (right if that file"
                         " is a copy: look at them)"),
        ) if count]
        good = not against
        print("RESULT: safe: no group split or fully marked, no mark added, the same files"
              if good else f"RESULT: NOT safe: {'; '.join(against)}")
    return 0 if good else 1


@contextlib.contextmanager
def _silent_log() -> Iterator[None]:
    """Drop the log and all other error output: they name files. File descriptor 2 goes
    too, for the scan's worker processes, exiftool and the picture libraries. This
    process must not write to the old ``sys.stderr`` meanwhile: on a Windows console
    that fails, and so does every later flush."""
    kept = os.dup(2)
    logger.disable("")
    try:
        with open(os.devnull, "w", encoding="utf-8") as nowhere, contextlib.redirect_stderr(nowhere):
            os.dup2(nowhere.fileno(), 2)
            yield
    finally:
        os.dup2(kept, 2)
        os.close(kept)
        logger.enable("")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        """The usual message repeats what was typed, which is a path."""
        raise ReplayError("the command is not complete or not known; see --help,"
                          " and put quotes around a path with a space")


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__.partition("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("export", help="scan, and keep what the scan learned")
    one.add_argument("--request", type=Path, required=True)
    one.add_argument("--facts", type=Path, required=True)
    one.add_argument("--out", type=Path, required=True)
    two = commands.add_parser("replay", help="group and mark again from kept facts")
    two.add_argument("--facts", type=Path, required=True)
    two.add_argument("--out", type=Path, required=True)
    two.add_argument("--read-videos", action="store_true",
                     help="read the videos again to compare them; opens no photo")
    three = commands.add_parser("compare", help="say what differs between two lists")
    three.add_argument("before", type=Path)
    three.add_argument("after", type=Path)
    three.add_argument("--same", action="store_true", help="fail on any difference")
    # Ctrl-C asks the scan to stop. The exception would leave its threads running and
    # print where Python lies.
    cancel = _CancelToken()
    before = signal.signal(signal.SIGINT, lambda number, frame: cancel.request())
    try:
        args = vars(parser.parse_args(argv))
        run = {"export": export, "replay": replay, "compare": compare}[args.pop("command")]
        if run is not compare:
            args["cancel"] = cancel
        with _silent_log():
            return run(**args)
    except Exception as error:  # noqa: BLE001 - its text may name a file
        if cancel():
            print("Stopped.")
            return 2
        if isinstance(error, ReplayError):
            print(f"ERROR: {error}")
            return 2
        where = traceback.extract_tb(error.__traceback__)[-1]
        print(f"ERROR: {type(error).__name__} in {Path(where.filename).name}:{where.lineno}"
              " (its text is left out, it may name a file)")
        return 2
    finally:
        signal.signal(signal.SIGINT, before)


if __name__ == "__main__":
    sys.exit(main())
