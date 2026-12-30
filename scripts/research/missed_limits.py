"""How far would other limits of today's comparison go, and what would they let in?

    python scripts/research/missed_limits.py --judged missed.json
    python scripts/research/missed_limits.py --judged missed.json --facts F --list scan.sqlite

``missed.json`` comes from ``missed_pairs.py``. The first form takes seconds: for each set of
limits it counts the judged pairs that would be joined, of those the app compares today and does
not join. The second one also asks the whole library: of all pairs the app compares today without
joining them, how many would come in with the best of these limits, by the time between the two
shots. Nobody has looked at those, but shots of different days that come in by the thousand cannot
be right. It takes some minutes, opens no photo, and prints numbers only.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, OrderedDict
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import missed_pairs as tool  # noqa: E402
from scanner import dedup  # noqa: E402
from scanner.camera_moved import Scene, shared_detail, _edges_fit, _light_fit  # noqa: E402
from scanner.hash_search import far_pairs, near_pairs  # noqa: E402

# How many pairs of the library one judged pair stands for, by the bits between the pHashes.
WEIGHTS = ((10, 97 / 50), (14, 343 / 50), (18, 960 / 50), (20, 864 / 50))
LIGHT = (-1.0, 0.2, 0.4, 0.5, 0.6, 0.7)
EDGES = (0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65)
DETAIL = (0.0, 0.5, 0.6, 0.7, 0.8)
COMPARED = (3, 4, 5)


def weight(one: dict) -> float:
    return next((w for bits, w in WEIGHTS if one["phash"] <= bits), WEIGHTS[-1][1])


def passes(one: dict, limits: tuple[float, float, float]) -> bool:
    return all(one[what] >= least for what, least in zip(("light", "edges", "detail"), limits, strict=True))


def best_limits(judged: list[dict]) -> list[tuple]:
    """For each number of wrong ones up to 2, the limits that bring the most."""
    asked = [one for one in judged if one["step"] in COMPARED and one["camera"] != "none"]
    count = Counter(one["verdict"] for one in asked)
    print("compared today, not joined, with a camera on both sides:", dict(count))
    found = []
    for limits in product(LIGHT, EDGES, DETAIL):
        inside = [one for one in asked if passes(one, limits)]
        same = [one for one in inside if one["verdict"] == "same"]
        wrong = sum(one["verdict"] == "different" for one in inside)
        found.append((wrong, round(sum(map(weight, same))), len(same), limits))
    chosen = []
    for wrong in range(3):
        print(f"\nat most {wrong} different: same, weighted, limits of light, edges and detail")
        # Of equal ones the strictest first.
        for one in sorted((f for f in found if f[0] <= wrong), key=lambda f: (-f[1], [-x for x in f[3]]))[:4]:
            print("  ", one[2], one[1], one[3])
            chosen.append(one[3])
    return list(OrderedDict.fromkeys(chosen))


def compared_today(library: tool.Library):
    """The pairs of pictures the app lays over each other, and that are in no common group."""
    pictures = [
        library.results[path] for paths in library.members.values() for path in paths
        if (hr := library.results[path]).dhash and hr.record.file_type != "png"
        and dedup._phash_entropy_ok(hr.phash, 4) and dedup._phash_dimension_ok(hr, 128)
    ]
    pictures.sort(key=lambda hr: str(hr.record.path))
    clear = [hr for hr in pictures if dedup._phash_quality_ok(hr, 16.0)]
    pairs = [
        (clear[i], clear[j])
        for i, found in near_pairs([int(hr.phash, 16) for hr in clear], [int(hr.dhash, 16) for hr in clear], 10, 10)
        for j, _, agrees in found if agrees is False
    ]
    pairs += [
        (pictures[i], pictures[j])
        for i, j, _ in far_pairs(
            [int(hr.phash, 16) for hr in pictures], [int(hr.dhash, 16) for hr in pictures],
            [not dedup._phash_quality_ok(hr, 16.0) for hr in pictures], 10,
        )
    ]
    paths = [(a, b, str(a.record.path), str(b.record.path)) for a, b in pairs]
    return [one for one in paths if library.group[one[2]] != library.group[one[3]]]


def when(a, b) -> str:
    gap = tool.apart(a, b)
    if gap is None:
        return "a date is missing"
    return "a minute" if gap <= tool.MINUTE else "a day" if gap <= tool.DAY else "more"


def whole_library(library: tool.Library, limits: list[tuple]) -> None:
    pairs = sorted(compared_today(library), key=lambda one: one[2:])
    print(f"\n{len(pairs)} pairs of the library are compared today and in no common group", flush=True)
    scenes: OrderedDict[str, Scene | None] = OrderedDict()

    def scene(path: str) -> Scene | None:
        if path in scenes:
            scenes.move_to_end(path)
        else:
            grey = library.grey(path)
            scenes[path] = None if grey is None else Scene(grey)
            if len(scenes) > 1500:
                scenes.popitem(last=False)
        return scenes[path]

    least = min(edges for _, edges, _ in limits)
    found: dict[tuple, dict[str, set]] = {one: {} for one in limits}
    all_of: Counter[str] = Counter()
    for a, b, path_a, path_b in pairs:
        time_ = when(a, b)
        all_of[time_] += 1
        one, other = scene(path_a), scene(path_b)
        if one is None or other is None or a.camera is None or b.camera is None:
            continue
        numbers = {"light": _light_fit(one, other), "edges": _edges_fit(one, other), "detail": 1.0}
        if numbers["edges"] < least:
            continue
        numbers["detail"] = shared_detail(one, other)
        groups = frozenset((library.group[path_a], library.group[path_b]))
        for each in limits:
            if passes(numbers, each):
                found[each].setdefault(time_, set()).add(groups)
    print("by the time between the two shots:", dict(all_of))
    print("\npairs of groups that would come in, with a camera in both files; by the time between them")
    for each, times in found.items():
        print("  ", each, {time_: len(times.get(time_, ())) for time_ in ("a minute", "a day", "more", "a date is missing")})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--judged", type=Path, required=True)
    parser.add_argument("--facts", type=Path)
    parser.add_argument("--list", type=Path)
    given = parser.parse_args()
    limits = best_limits(json.loads(given.judged.read_text(encoding="utf-8"))["judged"])
    if given.facts and given.list:
        whole_library(tool.Library(given.facts, given.list), limits)


if __name__ == "__main__":
    main()
