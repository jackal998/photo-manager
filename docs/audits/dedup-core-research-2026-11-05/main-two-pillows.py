"""Does the scan give the same answers about a library with two versions of Pillow? Read-only.

    python main-two-pillows.py read <list.sqlite> <out.jsonl> [every n-th photo]   # once in each environment
    python main-two-pillows.py compare <before.jsonl> <after.jsonl>

``read`` takes the code from the current folder, the photos from a list of the app, and opens
both for reading only. ``compare`` prints numbers; with ``--names`` also the paths, for use on
the owner's computer alone."""
from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import warnings

PHOTOS = ("jpeg", "png", "webp", "heic", "raw")


def _short(value: object) -> str | None:
    """Equal or not is all that is asked of hashes and pictures."""
    if value is None:
        return None
    data = value if isinstance(value, bytes) else repr(value).encode()
    return hashlib.sha256(data).hexdigest()[:16]


def _answers(path: str) -> dict[str, object] | None:
    from scanner.hasher import compute_hashes
    from scanner.media import get_file_type

    try:
        kind = get_file_type(Path(path))[0]
        if kind not in PHOTOS:
            return None
        sha, phash, dhash, mean, date, width, height, signals, _, rgb, grey, thumb, digest = compute_hashes(Path(path), kind)
    except Exception as error:  # noqa: BLE001  (as in the scan: such a file is named as unreadable)
        return {"path": path, "opens": False, "error": type(error).__name__}
    facts = sorted(map(repr, getattr(digest, "facts", ())))
    return {
        "path": path, "kind": kind, "opens": phash is not None, "sha": sha[:16], "hashes": [phash, dhash, mean], "size": [width, height],
        "pixels": [_short(rgb), _short(grey)], "thumb": _short(thumb), "date": date,
        "signals": {name: repr(value) for name, value in (signals or {}).items()},
        "digest": digest and [_short(digest.content), _short(facts)],
    }


def read(source: str, out: str, every: int) -> None:
    sys.path.insert(0, os.getcwd())
    import PIL

    import scanner.hasher  # noqa: F401  (it also lets Pillow open HEIC files)

    warnings.simplefilter("ignore")
    with sqlite3.connect(f"{Path(source).resolve().as_uri()}?mode=ro", uri=True) as conn:
        paths = [row[0] for row in conn.execute("SELECT DISTINCT source_path FROM migration_manifest ORDER BY source_path")]
    with open(out, "x", encoding="utf-8") as lines, ThreadPoolExecutor(4) as pool:
        for answers in pool.map(_answers, paths[::every]):
            if answers:
                lines.write(json.dumps(answers) + "\n")
    print("Pillow", PIL.__version__, "- photos asked for:", len(paths[::every]))


def compare(before: str, after: str, names: bool) -> None:
    old, new = ({(row := json.loads(line))["path"]: row for line in open(name, encoding="utf-8")} for name in (before, after))
    both = [path for path in old if path in new and old[path].get("sha") == new[path].get("sha")]
    print(f"photos: {len(both)} in both, {len(old.keys() ^ new.keys())} in one only, {len(old.keys() & new.keys()) - len(both)} not the same bytes or an error in one")
    found: dict[str, list[str]] = defaultdict(list)
    for path in old.keys() & new.keys():
        one, other = old[path], new[path]
        if one["opens"] != other["opens"]:
            found["opens only " + ("before" if one["opens"] else "after")].append(path)
        elif one["opens"]:
            if one["digest"] != other["digest"]:
                found["fingerprint " + ("new" if not one["digest"] else "lost" if not other["digest"] else "CHANGED")].append(path)
            if one["date"] != other["date"]:
                found["date " + ("new" if not one["date"] else "lost" if not other["date"] else "CHANGED")].append(path)
            for what in ("hashes", "size", "pixels", "thumb"):
                if one[what] != other[what]:
                    found[f"{what} differ"].append(path)
            for name in one["signals"].keys() | other["signals"].keys():
                if one["signals"].get(name) != other["signals"].get(name):
                    found[f"signal {name} differs"].append(path)
    print("with a fingerprint before:", sum(bool(row.get("digest")) for row in old.values()))
    for what, paths in sorted(found.items()):
        print(f"{what}: {len(paths)}", dict(Counter(old[path].get("kind", "?") for path in paths)))
        if names:
            print("   ", *paths[:20], sep="\n    ")
    if not found:
        print("no difference")


if __name__ == "__main__":
    if sys.argv[1] == "read":
        read(sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 1)
    else:
        compare(sys.argv[2], sys.argv[3], "--names" in sys.argv)
