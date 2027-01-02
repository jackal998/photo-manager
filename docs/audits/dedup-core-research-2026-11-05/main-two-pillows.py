"""Does the scan give the same answers about a library with two versions of Pillow? Read-only.

    python main-two-pillows.py read <list.sqlite> <out.jsonl> [every n-th photo]   # once in each environment
    python main-two-pillows.py compare <before.jsonl> <after.jsonl>
    python main-two-pillows.py pairs <list.sqlite> <out.jsonl> [every n-th group]  # once in each environment
    python main-two-pillows.py compare-pairs <before.jsonl> <after.jsonl>

``read`` takes the code from the current folder, the photos from a list of the app, and opens
both for reading only. ``pairs`` does to the photos of a group and the one with 100 % what the
scan does to two pictures: the percentage, and the checks that resize them. It decodes them
in full. SQLite may put two small files of its own beside the list while it reads it. ``compare`` prints numbers; with ``--names`` also the paths, for use on
the owner's computer alone."""
from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import io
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


def _told(source: str, sql: str) -> list[tuple]:
    """Rows of a list, and the folder is set for the code of the checkout."""
    sys.path.insert(0, os.getcwd())
    import PIL

    import scanner.hasher  # noqa: F401  (it also lets Pillow open HEIC files)

    warnings.simplefilter("ignore")
    print("Pillow", PIL.__version__)
    with closing(sqlite3.connect(f"{Path(source).resolve().as_uri()}?mode=ro", uri=True)) as conn:
        return conn.execute(sql).fetchall()


def _pair_answers(pair: tuple[str, str]) -> dict[str, object] | None:
    from loguru import logger
    from PIL import Image

    from scanner.dedup import _grey_identical
    from scanner.hasher import compute_hashes
    from scanner.media import get_file_type
    from scanner.similarity import Signature, percent, similarity
    from scanner.small_copy import DIFFERENCE_MAX, NotCompared, copy_difference
    from scanner.two_shots import Photo, are_two_shots

    logger.disable("scanner")  # it names the files
    kept, other = map(Path, pair)
    kinds = [get_file_type(path)[0] for path in (kept, other)]
    if not set(kinds) <= set(PHOTOS):
        return None
    answers: dict[str, object] = {"pair": pair, "kind": " & ".join(sorted(kinds))}
    try:
        read_ = [compute_hashes(path, kind) for path, kind in zip((kept, other), kinds, strict=True)]
        if None in (read_[0][-2], read_[1][-2]):
            return None
        value = similarity(*(Signature.from_image(Image.open(io.BytesIO(one[-2]))) for one in read_))
        answers |= {"value": value, "percent": percent(value, identical=False), "same grey": _grey_identical(read_[0][10], read_[1][10])}
        larger, smaller = sorted(zip(read_, (kept, other), strict=True), key=lambda one: (one[0][5] * one[0][6], str(one[1])), reverse=True)
        if "raw" not in kinds:
            answers["two shots"] = are_two_shots(Photo(larger[1]), Photo(smaller[1]))
            try:
                difference = copy_difference(larger[1], smaller[1])
            except NotCompared:
                difference = None
            answers |= {"difference": difference, "small copy": difference is not None and difference <= DIFFERENCE_MAX}
    except Exception as error:  # noqa: BLE001  (one file must not end the count)
        answers["error"] = type(error).__name__
    return answers


def pairs(source: str, out: str, every: int) -> None:
    groups: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for group, path, number in _told(
        source, "SELECT group_id, source_path, similarity FROM migration_manifest"
        " WHERE group_id IS NOT NULL AND similarity IS NOT NULL ORDER BY group_id, similarity DESC, source_path"
    ):
        groups[group].append((path, number))
    wanted = [
        (members[0][0], path)
        for members in list(groups.values())[::every] if members[0][1] == 100
        for path, number in members[1:] if number < 100
    ]
    done = 0
    with open(out, "x", encoding="utf-8") as lines, ThreadPoolExecutor(4) as pool:
        for answers in pool.map(_pair_answers, wanted):
            if answers:
                done += 1
                lines.write(json.dumps(answers) + "\n")
    print(f"groups: {len(list(groups)[::every])}, pairs: {len(wanted)}, of photos with a small picture: {done}")


def compare_pairs(before: str, after: str, names: bool) -> None:
    old, new = ({tuple((row := json.loads(line))["pair"]): row for line in open(name, encoding="utf-8")} for name in (before, after))
    both = sorted(old.keys() & new.keys())
    print(f"pairs in both: {len(both)}, in one only: {len(old.keys() ^ new.keys())}, with an error: {sum('error' in old[p] or 'error' in new[p] for p in both)}")
    print("kinds:", dict(Counter(old[pair]["kind"] for pair in both)))
    both = [pair for pair in both if "error" not in old[pair] and "error" not in new[pair]]
    for name in ("value", "difference"):
        gaps = [abs(old[p][name] - new[p][name]) for p in both if old[p].get(name) is not None and new[p].get(name) is not None]
        print(f"{name}: differs in {sum(map(bool, gaps))} of {len(gaps)}, at most by {max(gaps, default=0):.5f}")
    steps = Counter(new[pair]["percent"] - old[pair]["percent"] for pair in both)
    print("percentage, new minus old:", dict(sorted(steps.items())))
    print("percentage crosses 99:", sum((old[pair]["percent"] < 99) != (new[pair]["percent"] < 99) for pair in both))
    for name in ("percent", "same grey", "two shots", "small copy"):
        changed = [pair for pair in both if old[pair].get(name) != new[pair].get(name)]
        yes = "" if name == "percent" else f"yes {sum(bool(old[pair].get(name)) for pair in both)} before, "
        print(f"{name}: {yes}another answer in {len(changed)}")
        if names:
            print(*(f"    {one}\n    {other}" for one, other in changed[:10]), sep="\n")


def read(source: str, out: str, every: int) -> None:
    paths = [row[0] for row in _told(source, "SELECT DISTINCT source_path FROM migration_manifest ORDER BY source_path")]
    with open(out, "x", encoding="utf-8") as lines, ThreadPoolExecutor(4) as pool:
        for answers in pool.map(_answers, paths[::every]):
            if answers:
                lines.write(json.dumps(answers) + "\n")
    print("photos asked for:", len(paths[::every]))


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
    what, one, other = sys.argv[1:4]
    if what in ("read", "pairs"):
        (read if what == "read" else pairs)(one, other, int(sys.argv[4]) if len(sys.argv) > 4 else 1)
    else:
        (compare if what == "compare" else compare_pairs)(one, other, "--names" in sys.argv)
