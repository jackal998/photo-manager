"""Why are two near shots of one scene in no common group? Counts it on judged pairs.

    python scripts/research/missed_pairs.py --facts F --list scan.sqlite --pairs pairs.csv --out missed.json

``F`` is a facts file of ``scripts/scan_replay.py export``, ``scan.sqlite`` a list made from
it. ``pairs.csv`` (UTF-8, with a header) has the columns ``a``, ``b`` and ``verdict``: one file
of each side, as its path stands in the list, and what somebody saw (any words, the same ones
each time).

It answers two questions.

1. At which step does each pair drop out? It asks the functions of the app itself, for all
   pictures of the one side with all of the other, and names the furthest step any of them
   reached.
2. What would tell the pairs of one scene from the others? For that it tries a comparison that
   the app does not have (``votes``): small pieces of the one picture are looked for in the other
   one, and those count that are found with one common shift. People may move and the light may
   change, as long as the things around them stay. It is measured on the judged pairs, and on
   three sets nobody has to look at: neighbours in a burst that are in one group already, shots of
   one camera at most a minute apart in no common group, and shots of one camera more than a day
   apart, where a match is nearly always chance.

It opens no photo and changes nothing. What it prints and writes holds numbers and the words of
the verdicts, no name and no path.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import json
import random
import sys
import time
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

import numpy as np
from scipy.ndimage import maximum_filter, zoom

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

import scan_replay  # noqa: E402
from scanner import dedup  # noqa: E402
from scanner.camera_moved import (  # noqa: E402
    Scene, same_scene, shared_detail, surely_same_scene, _edges_fit, _has_detail, _light_fit,
)
from scanner.dedup import BURST_MAX_GAP_S  # noqa: E402
from scanner.media import is_video  # noqa: E402

MINUTE = 60
DAY = 24 * 3600
EACH_SIDE = 3  # pictures of a group that are compared

# --- Step by step, as the app does -----------------------------------------------------------

STEPS = (
    "no picture to compare, or a PNG",
    "too small, or a hash that says nothing",
    "both hashes too far apart: never compared",
    "compared: the light does not fit",
    "compared: hardly any detail",
    "compared: the edges do not fit",
    "fits, but the groups were not joined",
    "the hashes agree, but the groups were not joined",
)


def step_of(a, b, scene_a: Scene | None, scene_b: Scene | None) -> int:
    if scene_a is None or scene_b is None:
        return 0
    for one in (a, b):
        if not (one.phash and one.dhash and dedup._phash_entropy_ok(one.phash, 4) and dedup._phash_dimension_ok(one, 128)):
            return 1
    p, d = distances(a, b)
    dark = not (dedup._phash_quality_ok(a, 16.0) and dedup._phash_quality_ok(b, 16.0))
    if not dark and p <= 10 and d <= 10:
        return 7
    if (p > 10 and d > 10) if dark else (p > 16 and d > 10):
        return 2
    is_near = not dark and p <= 10
    if same_scene(scene_a, scene_b) if is_near else surely_same_scene(scene_a, scene_b, dark=dark):
        return 6
    if _light_fit(scene_a, scene_b) < (0.70 if is_near else 0.80):
        return 3
    if not is_near and not (_has_detail(scene_a) and _has_detail(scene_b)):
        return 4
    return 5


def distances(a, b) -> tuple[int, int]:
    return tuple((int(x, 16) ^ int(y, 16)).bit_count() for x, y in ((a.phash, b.phash), (a.dhash, b.dhash)))


# --- Small pieces, looked for in the other picture ---------------------------------------------

SIDE = 128
PIECE = 16
STEP = 8  # between two pieces of the one picture
FINE, COARSE = 2, 4  # between two places in the other one
LOOKED_AT_CLOSELY = 4
FITS = (0.6, 0.75)
LEAST_CONTRAST = 3.0  # grey levels: a piece with less is a wall or a sky
SCALES = (0.7, 0.84, 1.0, 1.19, 1.41)
# A camera held upright for the second shot: the grey pictures are square whatever the shape was.
TURNED = ((1.0, 1.0), (4 / 3, 3 / 4), (3 / 4, 4 / 3))


def _pieces(picture: np.ndarray, step: int) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    """Every piece with its mean taken away and its length made 1, and which ones have contrast."""
    windows = np.lib.stride_tricks.sliding_window_view(picture, (PIECE, PIECE))[::step, ::step]
    shape = windows.shape[:2]
    flat = windows.reshape(-1, PIECE * PIECE).astype(np.float32)
    flat = flat - flat.mean(1, keepdims=True)
    length = np.sqrt((flat * flat).sum(1))
    has = length >= LEAST_CONTRAST * PIECE
    return flat / np.maximum(length, 1e-3)[:, None], has, shape


class Pieces:
    def __init__(self, grey: bytes) -> None:
        picture = np.frombuffer(grey, np.uint8).reshape(SIDE, SIDE).astype(np.float32)
        self.picture = picture
        self.own, self.has, self.shape = _pieces(picture, STEP)
        self._changed: dict[tuple[float, float, int], tuple] = {}

    def changed(self, down: float, right: float, step: int) -> tuple:
        """The places of this picture made larger or smaller."""
        if (down, right, step) not in self._changed:
            picture = self.picture if (down, right) == (1, 1) else zoom(self.picture, (down, right), order=1)
            self._changed[down, right, step] = _pieces(picture, step)
        return self._changed[down, right, step]


def votes(a: Pieces, b: Pieces) -> dict:
    """The largest share of the pieces of ``a`` that are found in ``b`` with one common shift,
    over all sizes of ``b``. Only pieces that would lie inside ``b`` count, at least a third."""
    ways = list(product(SCALES, range(len(TURNED))))
    rough = [_votes(a, b, scale, turn, COARSE) for scale, turn in ways]
    first = sorted(range(len(ways)), key=lambda at: -rough[at]["share60"])[:LOOKED_AT_CLOSELY]
    close = [_votes(a, b, *ways[at], FINE) for at in first]
    return {**max(close, key=lambda found: found["share60"]), "share75": max(found["share75"] for found in close)}


def _votes(a: Pieces, b: Pieces, scale: float, turn: int, step: int) -> dict:
    count = int(a.has.sum())
    result = {f"share{int(fits * 100)}": 0.0 for fits in FITS} | {"n": 0, "of": count, "scale": scale, "turned": turn}
    places, has, (height, width) = b.changed(scale * TURNED[turn][0], scale * TURNED[turn][1], step)
    if count < 8 or min(height, width) * step < 16:
        return result
    rows, columns = np.unravel_index(np.flatnonzero(a.has), a.shape)
    found = np.where(has[None, :], a.own[a.has] @ places.T, -1).reshape(count, height, width)
    near = 2 * (4 // step) + 1  # a thing may have moved by 4 pixels
    found = maximum_filter(found, size=(1, near, near))
    ratio = STEP // step
    room = (a.shape[0] * ratio, a.shape[1] * ratio)
    of = np.zeros((height + room[0], width + room[1]), np.int32)
    hits = [np.zeros_like(of) for _ in FITS]
    for piece, row, column in zip(found, rows, columns, strict=True):
        at = np.s_[room[0] - row * ratio:room[0] - row * ratio + height, room[1] - column * ratio:room[1] - column * ratio + width]
        of[at] += 1
        for hit, fits in zip(hits, FITS, strict=True):
            hit[at] += piece >= fits
    enough = of >= max(8, count / 3)
    for hit, fits in zip(hits, FITS, strict=True):
        # A few pieces more in the divisor: ten of ten says less than a hundred of a hundred.
        share = np.where(enough, hit / (of + 5), 0)
        result[f"share{int(fits * 100)}"] = round(float(share.max()), 3)
        if fits == FITS[0]:
            result["n"] = int(hit[np.unravel_index(share.argmax(), share.shape)])
    return result


# --- The facts and the list --------------------------------------------------------------------


class Library:
    def __init__(self, facts: Path, listed: Path) -> None:
        self._held = contextlib.ExitStack()
        self._db = self._held.enter_context(scan_replay._reading(facts))
        about = self._db.execute("SELECT * FROM about").fetchone()
        if json.loads(about["shape"]) != scan_replay._shape():
            raise SystemExit("The facts are of another version of the app.")
        settings = json.loads(about["settings"])
        if (settings["threshold"], settings["dhash_threshold"]) != (10, 10):
            raise SystemExit("The scan had other limits than usual; the steps would be wrong.")
        self.results, self._id = {}, {}
        for row in self._db.execute("SELECT id, facts FROM file"):
            result = scan_replay._real(json.loads(row["facts"]))
            path = str(result.record.path)
            self.results[path], self._id[path] = result, row["id"]
        self.group, self.members = {}, defaultdict(list)
        with scan_replay._reading(listed) as db:
            for path, group, action in db.execute("SELECT source_path, group_id, action FROM migration_manifest"):
                if path in self.results and not is_video(path):
                    self.group[path] = group or path
                    # A copy shows nothing its original does not.
                    if action != "EXACT" and self.results[path].phash:
                        self.members[group or path].append(path)
        self._scenes: dict[str, Scene | None] = {}
        self._pieces: dict[str, Pieces | None] = {}

    def grey(self, path: str) -> bytes | None:
        return self._db.execute("SELECT grey128 FROM file WHERE id = ?", (self._id[path],)).fetchone()[0]

    def scene(self, path: str) -> Scene | None:
        if path not in self._scenes:
            grey = None if self.results[path].record.file_type == "png" else self.grey(path)
            self._scenes[path] = None if grey is None else Scene(grey)
        return self._scenes[path]

    def pieces(self, path: str) -> Pieces | None:
        if path not in self._pieces:
            if len(self._pieces) > 300:
                self._pieces.clear()  # they are large
            grey = self.grey(path)
            self._pieces[path] = None if grey is None else Pieces(grey)
        return self._pieces[path]

    def side(self, path: str) -> list[str]:
        found = self.members.get(self.group.get(path, path)) or [path]
        return found[:: max(1, len(found) // EACH_SIDE)][:EACH_SIDE]


def apart(a, b) -> float | None:
    return None if a.exif_date is None or b.exif_date is None else abs((a.exif_date - b.exif_date).total_seconds())


def compared(library: Library, a: str, b: str) -> dict:
    """Two pictures in the new way, in both directions: the lower share of the two."""
    one, other = library.pieces(a), library.pieces(b)
    if one is None or other is None:
        return {}
    there, back = votes(one, other), votes(other, one)
    low = min(there, back, key=lambda found: found["share60"])
    return {**low, "share75": min(there["share75"], back["share75"])}


def told(library: Library, a: str, b: str) -> dict:
    """All there is to say about one judged pair."""
    pairs = list(product(library.side(a), library.side(b)))
    results = library.results
    step = max(step_of(results[x], results[y], library.scene(x), library.scene(y)) for x, y in pairs)
    known = [distances(results[x], results[y]) for x, y in pairs if results[x].dhash and results[y].dhash]
    seconds = [gap for x, y in pairs if (gap := apart(results[x], results[y])) is not None]
    ways = [compared(library, x, y) for x, y in pairs]
    best = max(ways, key=lambda found: found.get("share60", -1))
    scenes = [(library.scene(x), library.scene(y)) for x, y in pairs]
    scenes = [(x, y) for x, y in scenes if x is not None and y is not None]
    cameras = [{results[path].camera for path in side} for side in (library.side(a), library.side(b))]
    camera = "none" if None in cameras[0] | cameras[1] else "same" if cameras[0] & cameras[1] else "other"
    return {
        "step": step,
        "phash": min((p for p, _ in known), default=None),
        "dhash": min((d for _, d in known), default=None),
        "seconds": min(seconds, default=None),
        "camera": camera,
        "sizes": [len(library.members.get(library.group.get(path, path), [path])) for path in (a, b)],
        "light": round(max((_light_fit(x, y) for x, y in scenes), default=-1), 2),
        "edges": round(max((_edges_fit(x, y) for x, y in scenes), default=-1), 2),
        "detail": round(max((shared_detail(x, y) for x, y in scenes), default=-1), 2),
        **best,
    }


# --- Sets nobody has to look at ----------------------------------------------------------------


def controls(library: Library, count: int, chance: random.Random) -> tuple[dict[str, list[tuple[str, str]]], dict[str, int]]:
    by_camera = defaultdict(list)
    for paths in library.members.values():
        for path in paths:
            hr = library.results[path]
            if hr.camera and hr.exif_date is not None and hr.record.file_type != "png":
                by_camera[hr.camera].append((hr.exif_date, path))
    burst, soon = [], []
    for shots in by_camera.values():
        shots.sort()
        for at, (when, path) in enumerate(shots):
            for later, other in shots[at + 1:]:
                gap = (later - when).total_seconds()
                if gap > MINUTE:
                    break
                if library.group[path] != library.group[other]:
                    soon.append((path, other))
                elif gap <= BURST_MAX_GAP_S:
                    burst.append((path, other))
    cameras = [shots for shots in by_camera.values() if (shots[-1][0] - shots[0][0]).total_seconds() > 30 * DAY]
    days, tries = [], 0
    while len(days) < count and cameras and tries < 100 * count:
        tries += 1
        (one, a), (other, b) = chance.sample(chance.choices(cameras, [len(shots) for shots in cameras])[0], 2)
        if abs((one - other).total_seconds()) > DAY and library.group[a] != library.group[b]:
            days.append((a, b))
    return {
        "burst, one group": chance.sample(burst, min(count, len(burst))),
        "within a minute, no common group": chance.sample(soon, min(count, len(soon))),
        "more than a day apart": days,
    }, {"burst, one group": len(burst), "within a minute, no common group": len(soon)}


def spread(numbers: list[float]) -> list[float]:
    return [round(float(q), 3) for q in np.quantile(numbers, (0, .05, .25, .5, .75, .9, .95, .99, 1))] if numbers else []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("facts", "list", "pairs", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--controls", type=int, default=300, help="pairs in each set nobody looks at")
    given = parser.parse_args()
    if given.out.resolve().is_relative_to(REPO):
        parser.error("--out must not lie in the checkout")
    given.out.write_text("", encoding="utf-8")

    started = time.monotonic()
    library = Library(given.facts, given.list)
    print(f"facts and list read, {time.monotonic() - started:.0f} s", flush=True)
    judged, unknown, joined = [], 0, 0
    with given.pairs.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            a, b = row["a"], row["b"]
            if a not in library.group or b not in library.group:
                unknown += 1
            elif library.group[a] == library.group[b]:
                joined += 1
            else:
                judged.append({"verdict": row["verdict"].strip(), **told(library, a, b)})
    print(f"{len(judged)} judged pairs, {time.monotonic() - started:.0f} s", flush=True)

    sets, sizes = controls(library, given.controls, random.Random(1))
    others = {}
    for name, pairs in sets.items():
        rows = []
        for a, b in pairs:
            found = compared(library, a, b)
            if found:
                p, d = distances(library.results[a], library.results[b])
                rows.append([p, d, apart(library.results[a], library.results[b]), found["share60"], found["share75"], found["n"]])
        others[name] = {
            "of": sizes.get(name),
            "share60": spread([row[3] for row in rows]),
            "share75": spread([row[4] for row in rows]),
            "rows": rows,
        }
        print(f"{name}: {len(rows)} pairs, {time.monotonic() - started:.0f} s", flush=True)

    steps = defaultdict(Counter)
    for one in judged:
        steps[one["verdict"]][STEPS[one["step"]]] += 1
    result = {
        "not_in_the_facts": unknown, "in_one_group_now": joined,
        "steps": {verdict: dict(found) for verdict, found in steps.items()},
        "judged": judged, "others": others,
    }
    given.out.write_text(json.dumps(result), encoding="utf-8")

    print("\nWhere the pairs drop out")
    for verdict, found in sorted(steps.items()):
        print(f"  {verdict}")
        for step in STEPS:
            if found[step]:
                print(f"    {found[step]:4}  {step}")
    if unknown or joined:
        print(f"  left out: {unknown} not in the facts or no picture, {joined} in one group")
    print("\nThe judged pairs, one line each: verdict | step phash dhash seconds camera sizes | light edges detail |"
          " share60 share75 n of scale turned")
    for one in judged:
        print(one["verdict"], "|", one["step"], one["phash"], one["dhash"], one["seconds"], one["camera"],
              "+".join(map(str, one["sizes"])), "|", one["light"], one["edges"], one["detail"], "|",
              *(one.get(what) for what in ("share60", "share75", "n", "of", "scale", "turned")))
    print("\nSets nobody looked at: the lowest, 5, 25, 50, 75, 90, 95, 99 %, the highest")
    for name, found in others.items():
        print(f"  {name} ({len(found['rows'])} of {found['of'] or 'many'})")
        print("    share60", *found["share60"])
        print("    share75", *found["share75"])


if __name__ == "__main__":
    main()
