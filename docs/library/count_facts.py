"""How much a scanned list already knows about its photos. Prints counts only, no names.

    python docs/library/count_facts.py            # the list of the simple cleanup
    python docs/library/count_facts.py LIST.sqlite

Opens the list read only and changes nothing. The numbers decide the order of the work in
plan.md: how many photos have a place, and how many have no date.
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import sys

_VIDEO = ("mov", "mp4", "m4v", "avi", "mkv", "3gp", "mts", "m2ts", "wmv", "mpg", "mpeg", "webm")


def main() -> int:
    data = os.environ.get("PHOTO_MANAGER_DATA_DIR") or Path.home() / "AppData" / "Local" / "PhotoManager"
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(data) / "cleaning.sqlite"
    if not path.is_file():
        print("There is no list there. Give the list file as the first argument.")
        return 1
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT source_path, source_hash, shot_date, gps_present FROM migration_manifest"
            " WHERE outcome <> 'deleted'"
        ).fetchall()
    finally:
        db.close()

    # One picture for each content: byte copies would count a photo twice.
    photos: dict[str, tuple[bool, bool, bool]] = {}
    for name, content, taken, place in rows:
        is_video = name.rsplit(".", 1)[-1].lower() in _VIDEO
        photos[content or name] = (is_video, bool(taken), bool(place))

    print(f"files {len(rows):,}, different contents {len(photos):,}")
    for title, wanted in (("photos", False), ("videos", True)):
        of_kind = [facts for facts in photos.values() if facts[0] is wanted]
        total = len(of_kind) or 1
        dated, placed = (sum(facts[at] for facts in of_kind) for at in (1, 2))
        print(
            f"{title} {len(of_kind):,}: with a date {dated:,} ({dated / total:.0%}),"
            f" with a place {placed:,} ({placed / total:.0%})"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
