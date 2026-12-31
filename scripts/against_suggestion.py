"""How often the user decides otherwise than the app suggests, by kind of group.

    python scripts/against_suggestion.py LIST.sqlite

Prints numbers only: no path, no file name. Reads a copy of the list, so the list itself is
only read (what a crash has left in the journal beside it goes into the list, as whenever it is
opened). Run it before Execute: a group of which a file is deleted or skipped cannot be compared
any more, and is counted apart.

A group counts when it is decided, in the way of grouping that the list is in now. What counts is how
it is marked now, against what "Keep best" would do; the clip of a Live Photo follows its photo and is
not looked at. A decided group in which the user changed no mark and no lock is counted apart too: the
list does not say whether the user looked and kept everything, or pressed "Leave the rest as is".
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Any

from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.app_service.review_service import load_review  # noqa: E402
from infrastructure.copies_facts import open_to_read  # noqa: E402

KINDS = ("copies", "look-alike", "burst", "video")
ANSWERS = {
    "same": "as suggested",
    "more_kept": "kept a file that was to go",
    "more_deleted": "deleted a file that was to stay",
    "other_kept": "both: another file stays",
    "unsaid": "handled, nothing changed",
}

# Newest first. The log goes along to a new scan, the marks do not.
_LOG_SQL = """
SELECT source_path, source = 'user', old_decision, old_locked, new_decision, new_locked
  FROM decision_log ORDER BY id DESC
"""
_STATE_SQL = "SELECT source_path, user_decision, is_locked FROM migration_manifest"
_GONE_SQL = "SELECT DISTINCT group_id FROM migration_manifest WHERE outcome != '' AND group_id IS NOT NULL"
_GROUPS_SQL = "SELECT source_path, group_id FROM migration_manifest"


def changed_by_user(conn: sqlite3.Connection) -> set[str]:
    """The files that are not marked or locked as before the user's changes. Each file's log is
    read back from how it is now, as far as it fits: an entry of before the last scan does not."""
    now = {path: (decision, locked) for path, decision, locked in conn.execute(_STATE_SQL)}
    before = dict(now)
    ended: set[str] = set()
    for path, is_user, old_decision, old_locked, new_decision, new_locked in conn.execute(_LOG_SQL):
        if path in ended or path not in now:
            continue
        if is_user and before[path] == (new_decision, new_locked):
            before[path] = (old_decision, old_locked)
        else:
            ended.add(path)
    return {path for path in now if before[path] != now[path]}


def without_clips(items: Collection[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """As ``splitClips`` in frontend/src/lib/decide/clips.ts: a clip has its photo beside it."""
    stills = {(item["live_capture"], item["folder"]) for item in items if item["media_type"] != "video"}
    return [
        item for item in items
        if item["media_type"] != "video" or not item["live_capture"]
        or (item["live_capture"], item["folder"]) not in stills
    ]


def kind_of(items: Collection[Mapping[str, Any]]) -> str:
    """The first that fits: only videos; a burst; something in it is called a copy; or alike."""
    if all(item["media_type"] == "video" for item in items):
        return "video"
    # Two shots of one: a single one, with its own copy, is a group of copies.
    if any(item["burst_joined"] for item in items) or sum(item["keep_all"] for item in items) > 1:
        return "burst"
    if any(item["suggestion"] == "delete" or item["action"] == "EXACT" for item in items):
        return "copies"
    return "look-alike"


def answer_of(items: Collection[Mapping[str, Any]], touched: Collection[str]) -> str:
    """One of :data:`ANSWERS`."""
    if not any(item["file_path"] in touched for item in items):
        return "unsaid"
    marked = {item["file_path"] for item in items if item["user_decision"] == "delete"}
    suggested = {item["file_path"] for item in items if item["suggestion"] == "delete"}
    return {
        (False, False): "same", (True, False): "more_kept", (False, True): "more_deleted", (True, True): "other_kept",
    }[bool(suggested - marked), bool(marked - suggested)]


def count(list_path: Path) -> tuple[dict[str, Counter[str]], int]:
    """How many decided groups of each kind have each answer; and how many groups lack a file by now."""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "list.sqlite"
        # Not a copy of the file: what is still in the journal beside it counts too.
        with closing(open_to_read(str(list_path))) as source, closing(sqlite3.connect(copy)) as target:
            source.backup(target)
            touched = changed_by_user(target)
            gone = {group for (group,) in target.execute(_GONE_SQL)}
            group_of = dict(target.execute(_GROUPS_SQL).fetchall())
        groups = load_review(str(copy))["groups"]
    answers: dict[str, Counter[str]] = defaultdict(Counter)
    for group in groups:
        items = group["items"]
        # Below zero: a marked file that is in no group of this way of grouping.
        if group["group_number"] < 0 or not group["handled"]:
            continue
        if gone.isdisjoint(group_of[item["file_path"]] for item in items):
            answers[kind_of(items)][answer_of(without_clips(items), touched)] += 1
    return answers, len(gone)


def table(answers: Mapping[str, Counter[str]], gone: int) -> str:
    if not answers:
        return f"Nothing decided yet. Left out: {gone} groups of which a file is deleted or skipped already."
    lines = ["| kind | decided | otherwise than suggested | " + " | ".join(ANSWERS.values()) + " |",
             "|---" * (len(ANSWERS) + 3) + "|"]
    total: Counter[str] = Counter()
    for kind in KINDS:
        total += answers.get(kind, Counter())
    for kind, found in (*((kind, answers.get(kind, Counter())) for kind in KINDS), ("all", total)):
        decided = sum(found.values()) - found["unsaid"]
        other = decided - found["same"]
        share = f"{other} ({100 * other / decided:.0f}%)" if decided else "0"
        lines.append(f"| {kind} | {decided} | {share} | " + " | ".join(str(found[one]) for one in ANSWERS) + " |")
    lines.append(f"\nLeft out: {gone} groups of which a file is deleted or skipped already.")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        sys.exit("usage: python scripts/against_suggestion.py LIST.sqlite")
    logger.remove()  # the app's own lines name files
    print(table(*count(Path(sys.argv[1]))))
