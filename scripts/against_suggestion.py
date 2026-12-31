"""How often the user decides otherwise than the app suggests, by kind of group.

    python scripts/against_suggestion.py LIST.sqlite

Prints numbers only: no path, no file name. Reads a copy of the list, so the list itself is
only read. Run it before Execute: a group of which a file is gone cannot be compared any more,
and is counted apart.

A group counts as decided when it is handled, or when the user has changed a mark or a lock in it since
the scan. What counts is how it is marked now, against what "Keep best" would do. A group
that is handled without any change to a mark or a lock is counted apart too: the list does not say
whether the user looked and kept everything, or pressed "Leave the rest as is".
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

_TOUCHED_SQL = """
SELECT DISTINCT source_path FROM decision_log
 WHERE source = 'user' AND (old_decision != new_decision OR old_locked != new_locked)
   AND id > (SELECT COALESCE(MAX(id), 0) FROM decision_log WHERE verb = 'scan_auto_select')
"""
_GONE_SQL = "SELECT DISTINCT group_id FROM migration_manifest WHERE outcome = 'deleted' AND group_id IS NOT NULL"
_GROUPS_SQL = "SELECT source_path, group_id FROM migration_manifest"


def kind_of(items: Collection[Mapping[str, Any]]) -> str:
    """The first that fits: only videos; a burst; something in it is called a copy; or alike."""
    if all(item["media_type"] == "video" for item in items):
        return "video"
    if any(item["burst_joined"] or item["keep_all"] for item in items):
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
            touched = {path for (path,) in target.execute(_TOUCHED_SQL)}
            gone = {group for (group,) in target.execute(_GONE_SQL)}
            group_of = dict(target.execute(_GROUPS_SQL).fetchall())
        groups = load_review(str(copy))["groups"]
    answers: dict[str, Counter[str]] = defaultdict(Counter)
    for group in groups:
        items = group["items"]
        paths = {item["file_path"] for item in items}
        is_decided = group["handled"] or paths & touched
        if len(items) > 1 and is_decided and gone.isdisjoint(group_of[path] for path in paths):
            answers[kind_of(items)][answer_of(items, touched)] += 1
    return answers, len(gone)


def table(answers: Mapping[str, Counter[str]], gone: int) -> str:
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
    lines.append(f"\nLeft out: {gone} groups of which a file is gone already.")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        sys.exit("usage: python scripts/against_suggestion.py LIST.sqlite")
    print(table(*count(Path(sys.argv[1]))))
