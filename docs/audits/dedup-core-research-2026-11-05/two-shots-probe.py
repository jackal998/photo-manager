"""Do two files that look alike come from two presses of the shutter? Measured on real
photos, for the groups that still ask the user. Read-only.

    python docs/audits/dedup-core-research-2026-11-05/two-shots-probe.py LIST.sqlite RESULT.jsonl

One picture is laid over the other (size, angle, place). What a lens correction or a
straightened wall can explain is taken out as one smooth bend of the whole picture. If
parts of the picture are still elsewhere, something moved between two shots. Areas where
a colour is blown out or black are left out, because an edit moves their edges. A part
counts as moved only when it is found elsewhere as sharp as it was: a camera that blurs
the background of a portrait moves the edges there too, but it was one press.

Second look, found on the real list by the session on the owner's computer: when half of
the detailed blocks are the same in place, nothing moved, whatever the first look says.

The answer is "two shots" or "not shown". The second is no proof of a copy: two shots of
something far away, or from a tripod, differ in nothing this can see.

It is also asked about pairs whose answer is known:
  known two shots     two files of one group whose cameras wrote other digits below the second
  known smaller copy  smaller copies that the scan has already confirmed
  edit ...            copies made here, in memory, from photos of the list

The list is opened with mode=ro and the photos for reading only. Give it a copy of the list:
SQLite may still put its two small helper files beside it. Nothing else is written but
RESULT, which holds real paths and must stay on this computer: a place inside a checkout
is refused. What is printed holds counts and shares only. No network.

The first version missed its pass line on real photos (2 of 60 edits and about 3 of 100
open pairs were wrong, most of them portraits with a blurred background), and could not
open HEIC. So pairs that it judged are no proof for this version. ``--seen RESULT`` names
its result file; the pairs that have a verdict there are counted apart.

The limits below are not to be changed after a run.

Pass line, the same as for the first version:
  1. known smaller copies called "two shots": none
  2. edits made here called "two shots": at most 1 in 100
  3. open pairs called "two shots" that the eye sees as one shot: at most 1 in 100, and
     none when there are fewer than 100; only pairs that were not seen before count
  4. worth building only when at least 40 groups are settled by it
How many of the known two shots are found is told, but is no condition: a pair that is not
found is asked about as before.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import chain, combinations
from pathlib import Path

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")  # one core for each worker
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import numpy as np  # noqa: E402
from loguru import logger  # noqa: E402
from numpy.lib.stride_tricks import sliding_window_view  # noqa: E402
from PIL import Image, ImageEnhance, ImageFilter  # noqa: E402
from scipy.ndimage import affine_transform, gaussian_filter, maximum_filter, uniform_filter  # noqa: E402

from core.app_service.review_view import _live_captures, _suggestions  # noqa: E402
from core.services.auto_select import SMALLER_COPY_REASON, _is_raw_path  # noqa: E402
from core.services.group_question import is_settled_by, open_files  # noqa: E402
from infrastructure.list_settings import LOOK_ALIKES  # noqa: E402
from infrastructure.manifest_repository import _SKIPPED_LIVE_SQL, _live_photos, _load_sql, _records  # noqa: E402
import scanner.hasher  # noqa: E402, F401  (makes Pillow able to open HEIC, in every worker)
from scanner.media import is_video  # noqa: E402
from scanner.other_shot import differ_below_a_second  # noqa: E402
from scanner.thumbnail import turn_upright  # noqa: E402

logger.remove()  # its messages name files
Image.MAX_IMAGE_PIXELS = 120_000_000

# --- fixed before the run -------------------------------------------------------------
TWO_SHOTS_FIELDS = 0.08  # share of the 6 x 6 fields of the picture that lie elsewhere
TWO_SHOTS_POINTS = 0.05  # share of the points that lie elsewhere
OFF = 0.5  # pixels of the compared picture (long side at most 1024)
FIT_MIN = 0.97  # correlation of a part with the place where it is found
SHARPNESS_MAX = 1.2  # how many times sharper one side of it may be
STILL_MAX = 0.5  # share of the detailed blocks that are the same in place
# --------------------------------------------------------------------------------------
STAYING_MAX = 6  # so many files that stay are compared with one open file
SAMPLE = 60  # pairs of each known kind
EDITED = 40  # photos that edits are made from


class NotJudged(Exception):
    """The reason, in fixed words: it is printed."""


# ---------------------------------------------------------------- the measure
_LONG, _COARSE, _HALF, _REACH = 1024, 128, 12, 8


class Picture:
    """A grey picture, and where a colour is at its end."""

    def __init__(self, grey: Image.Image, full: Image.Image) -> None:
        self.grey, self.full = grey, full
        self.width, self.height = grey.size

    @classmethod
    def of(cls, image: Image.Image) -> Picture:
        colours = np.asarray(image.convert("RGB"))
        full = ((colours >= 250) | (colours <= 5)).any(2)
        picture = cls(image.convert("L"), Image.fromarray(full.astype("u1") * 255))
        scale = _LONG / max(image.size)
        return picture if scale >= 1 else picture.scaled(scale)

    def scaled(self, scale: float) -> Picture:
        size = max(8, round(self.width * scale)), max(8, round(self.height * scale))
        return Picture(self.grey.resize(size, Image.Resampling.LANCZOS), self.full.resize(size, Image.Resampling.BOX))


def _edges(values: np.ndarray) -> np.ndarray:
    return values - uniform_filter(values, 9, mode="nearest")


def _laid_over(a: Picture, b: Picture) -> tuple[float, np.ndarray]:
    """The centre of ``b`` tried on ``a`` at many sizes and angles: how well the best one
    fits, and the 2 x 3 matrix that takes a point (x, y) of ``a`` to ``b``."""
    scale_a, n = _COARSE / max(a.width, a.height), 192
    ground = _edges(np.asarray(a.scaled(scale_a).grey, "f4"))
    spectra = np.fft.rfft2(np.stack([ground, ground**2]), (n, n))
    best = (-1.0, 1.0, 0.0, 0.0, 0.0)
    for share in np.geomspace(0.5, 1.2, 23):
        scale_b = scale_a * share * a.width / b.width
        reduced = b.scaled(scale_b).grey
        for angle in np.arange(-6, 6.1, 1.5):
            part = _edges(np.asarray(reduced.rotate(angle, Image.Resampling.BILINEAR), "f4"))
            high, wide = part.shape
            part = part[int(high * 0.1) : high - int(high * 0.1), int(wide * 0.1) : wide - int(wide * 0.1)]
            high, wide = part.shape
            if high > ground.shape[0] or wide > ground.shape[1]:
                continue
            part = part - part.mean()
            shape, one = (np.fft.rfft2(p, (n, n)).conj() for p in (part, np.ones_like(part)))
            found = np.fft.irfft2(np.stack([spectra[0] * shape, spectra[0] * one, spectra[1] * one]), (n, n))
            found = found[:, : ground.shape[0] - high + 1, : ground.shape[1] - wide + 1]
            spread = np.maximum(found[2] - found[1] ** 2 / part.size, 1) * max((part**2).sum(), 1)
            fits = found[0] / np.sqrt(spread)
            top, left = np.unravel_index(fits.argmax(), fits.shape)
            if fits[top, left] > best[0]:
                best = (float(fits[top, left]), scale_b, float(angle), left + wide / 2, top + high / 2)
    fit, scale_b, angle, x, y = best
    turn = np.radians(angle)
    matrix = np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]]) * scale_a / scale_b
    return fit, np.c_[matrix, np.array([b.width / 2, b.height / 2]) - matrix @ (np.array([x, y]) / scale_a)]


def _box_sum(values: np.ndarray, side: int) -> np.ndarray:
    total = np.pad(values.astype("f8"), ((0, 0), (1, 0), (1, 0))).cumsum(1).cumsum(2)
    return total[:, side:, side:] - total[:, :-side, side:] - total[:, side:, :-side] + total[:, :-side, :-side]


def _moves(a: Picture, b: Picture, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(points of a, how far each lies elsewhere in b, which are found there as sharp)``."""
    high, wide = a.height, a.width
    flipped = matrix[:, [1, 0, 2]][::-1]
    linear, offset = flipped[:, :2], flipped[:, 2]
    over = affine_transform(np.asarray(b.grey, "f4"), linear, offset, (high, wide), order=3, cval=-999)
    inside = maximum_filter((over <= -200).astype("u1"), 7) == 0
    over = gaussian_filter(np.where(inside, over, 0), 0.8)
    ground = gaussian_filter(np.asarray(a.grey, "f4"), 0.8)
    full = np.asarray(a.full, "f4") / 255
    full = full + affine_transform(np.asarray(b.full, "f4") / 255, linear, offset, (high, wide), order=1)
    side, reach = 2 * _HALF + 1, _HALF + _REACH
    usable = uniform_filter(full, side) < 0.03
    down, right = np.gradient(ground)
    dd, rr, dr = (uniform_filter(v, 7) for v in (down * down, right * right, down * right))
    corner = np.where(usable, (dd + rr) / 2 - np.sqrt(((dd - rr) / 2) ** 2 + dr**2), 0)
    points, step = [], max(12, min(high, wide) // 28)
    for top in range(reach, high - reach - step + 1, step):
        for left in range(reach, wide - reach - step + 1, step):
            cell = corner[top : top + step, left : left + step]
            row, column = np.unravel_index(cell.argmax(), cell.shape)
            y, x = top + row, left + column
            around = inside[y - reach : y + reach + 1 : 5, x - reach : x + reach + 1 : 5]
            if cell.max() >= 1.5 and y + reach < high and x + reach < wide and around.all():
                points.append((x, y))
    if len(points) < 12:
        raise NotJudged("too little detail")
    at = np.array(points)
    patches = sliding_window_view(ground, (side, side))[at[:, 1] - _HALF, at[:, 0] - _HALF]
    fields = sliding_window_view(over, (2 * reach + 1,) * 2)[at[:, 1] - reach, at[:, 0] - reach]
    patches = patches - patches.mean((1, 2), keepdims=True)
    places = 2 * _REACH + 1
    product = np.fft.rfft2(fields, (64, 64)) * np.fft.rfft2(patches, (64, 64)).conj()
    fits = np.fft.irfft2(product, (64, 64))[:, :places, :places]
    spread = np.maximum(_box_sum(fields.astype("f8") ** 2, side) - _box_sum(fields, side) ** 2 / side**2, 1)
    fits = fits / np.sqrt(spread * np.maximum((patches**2).sum((1, 2)), 1)[:, None, None])
    index = np.arange(len(at))
    row, column = np.divmod(fits.reshape(len(at), -1).argmax(1), places)
    top = fits[index, row, column]
    good = (top > 0.75) & (row > 0) & (row < places - 1) & (column > 0) & (column < places - 1)
    index, row, column, top = index[good], row[good], column[good], top[good]

    def between(before: np.ndarray, after: np.ndarray) -> np.ndarray:
        return (before - after) / (2 * (before - 2 * top + after) - 1e-9)

    move_x = column - _REACH + between(fits[index, row, column - 1], fits[index, row, column + 1])
    move_y = row - _REACH + between(fits[index, row - 1, column], fits[index, row + 1, column])
    at, moves = at[good], np.stack([move_x, move_y], 1)
    return at, moves, _found_as_sharp(ground, over, at, np.stack([column - _REACH, row - _REACH], 1))


def _found_as_sharp(ground: np.ndarray, over: np.ndarray, at: np.ndarray, moves: np.ndarray) -> np.ndarray:
    side = 2 * _HALF + 1

    def parts(values: np.ndarray, where: np.ndarray) -> np.ndarray:
        found = sliding_window_view(values, (side, side))[where[:, 1] - _HALF, where[:, 0] - _HALF]
        return found - found.mean((1, 2), keepdims=True)

    def sharpness(values: np.ndarray, where: np.ndarray, whole: np.ndarray) -> np.ndarray:
        # The fine part against all of it, so that more contrast is not taken for sharper.
        return parts(values - gaussian_filter(values, 1.5), where).std((1, 2)) / np.maximum(whole.std((1, 2)), 1e-3)

    there = at + moves
    one, other = parts(ground, at), parts(over, there)
    fit = (one * other).sum((1, 2)) / np.sqrt(np.maximum((one**2).sum((1, 2)) * (other**2).sum((1, 2)), 1e-6))
    ratio = np.maximum(sharpness(ground, at, one), 1e-6) / np.maximum(sharpness(over, there, other), 1e-6)
    return (fit >= FIT_MIN) & (np.maximum(ratio, 1 / ratio) <= SHARPNESS_MAX)


def still_share(one: Image.Image, other: Image.Image) -> float:
    """Share of the detailed 16 x 16 blocks that are the same in both, laid over each other
    as they are, at 512 pixels."""
    scale = 512 / max(one.size)
    size = max(16, round(one.width * scale)), max(16, round(one.height * scale))

    def blocks(image: Image.Image) -> np.ndarray:
        values = np.asarray(image.convert("L").resize(size, Image.Resampling.LANCZOS), "f4")
        rows, columns = size[1] // 16, size[0] // 16
        values = values[: rows * 16, : columns * 16].reshape(rows, 16, columns, 16)
        return values.swapaxes(1, 2).reshape(rows * columns, -1)

    a, b = blocks(one), blocks(other)
    detail = a.std(1) > 6
    return float(((a - b).std(1)[detail] < 0.25 * a.std(1)[detail]).mean()) if detail.any() else 1.0


def _left_over(known: np.ndarray, moves: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """What of the moves one rule for the whole picture leaves, in pixels, and that rule.
    Points that do not follow it count less and less, so a person who moved does not
    bend the rule."""
    weight = np.ones(len(known))
    for _ in range(12):
        rule = np.linalg.lstsq(known * weight[:, None], moves * weight[:, None], rcond=None)[0]
        far = np.hypot(*(moves - known @ rule).T)
        weight = 1 / np.maximum(far / max(float(np.median(far)) * 1.5, 0.05), 1) ** 1.5
    return far, rule


def shot_measure(a: Picture, b: Picture) -> dict[str, float]:
    fit, matrix = _laid_over(a, b)
    if fit < 0.93:
        other_fit, other = _laid_over(b, a)
        if other_fit > fit:
            a, b, fit, matrix = b, a, other_fit, other
    if fit < 0.35:
        raise NotJudged("does not lie over each other")
    scale = float(np.sqrt(abs(np.linalg.det(matrix[:, :2]))))
    if scale < 1:  # both at the size of the smaller one: nothing is enlarged
        a = a.scaled(scale)
        matrix[:, :2] /= scale
    for level in (4, 2, 1):
        near = matrix.copy()
        near[:, 2] /= level
        points, moves, sharp = _moves(a.scaled(1 / level), b.scaled(1 / level), near)
        if len(points) < 12:
            raise NotJudged("does not lie over each other in detail")
        if level > 1:
            rule = _left_over(np.c_[points, np.ones(len(points))], moves)[1]
            matrix[:, 2] += near[:, :2] @ rule[2] * level
            matrix[:, :2] += matrix[:, :2] @ rule[:2].T
    points, moves = points[sharp], moves[sharp]
    if len(points) < 40:
        raise NotJudged("too few points that are as sharp in both")
    x, y = points[:, 0] / a.width * 2 - 1, points[:, 1] / a.height * 2 - 1
    bend = np.stack([x**i * y**j for i in range(4) for j in range(4 - i)], 1)
    far = _left_over(bend, moves)[0]
    field = points[:, 1] * 6 // a.height * 6 + points[:, 0] * 6 // a.width
    middles = [np.median(far[field == f]) for f in np.unique(field) if (field == f).sum() >= 3]
    return {
        "fields": float(np.mean(np.array(middles) > 0.4)) if middles else 0.0,
        "points": float((far > OFF).mean()),
        "far90": float(np.quantile(far, 0.9)),
        "evidence": len(points),
        "scale": scale,
    }


# ---------------------------------------------------------------- one pair
def _upright(content: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(content)) as image:
            turn_upright(image)
            return image.convert("RGB")
    except Exception:  # noqa: BLE001  (a damaged file raises almost anything)
        raise NotJudged("does not decode") from None


def judge(one: bytes, other: bytes) -> dict:
    started = time.perf_counter()
    try:
        pictures = _upright(one), _upright(other)
        said = shot_measure(*map(Picture.of, pictures)) | {"still": still_share(*pictures)}
        moved = said["fields"] >= TWO_SHOTS_FIELDS and said["points"] >= TWO_SHOTS_POINTS
        two = moved and said["still"] < STILL_MAX
        said["held back"] = moved and not two
        said["verdict"] = "two shots" if two else "not shown"
    except NotJudged as reason:
        said = {"verdict": "not judged", "why": str(reason)}
    except Exception as error:  # noqa: BLE001  (one odd file must not end the run)
        said = {"verdict": "not judged", "why": f"failed: {type(error).__name__}"}
    return said | {"seconds": time.perf_counter() - started}


def judge_files(job: tuple[str, str, str]) -> dict:
    kind, one, other = job
    row = {"kind": kind, "one": one, "other": other}
    try:
        contents = Path(one).read_bytes(), Path(other).read_bytes()
    except OSError:
        return row | {"verdict": "not judged", "why": "cannot be read", "seconds": 0.0}
    return row | judge(*contents)


# ---------------------------------------------------------------- pairs with a known answer
def _jpeg(image: Image.Image, quality: int) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def _portrait(image: Image.Image, dice: random.Random) -> Image.Image:
    """The background blurred, as a camera does it for a portrait: an oval stays sharp."""
    wide, high = image.size
    down, right = np.mgrid[0:256, 0:256] / 256
    away = np.hypot((right - dice.uniform(0.35, 0.65)) / dice.uniform(0.13, 0.28),
                    (down - dice.uniform(0.45, 0.65)) / dice.uniform(0.25, 0.42))
    mask = Image.fromarray((np.clip((1.05 - away) * 10, 0, 1) * 255).astype("u1")).resize((wide, high))
    blurred = image.filter(ImageFilter.GaussianBlur(dice.uniform(1.5, 14) * max(wide, high) / 1600))
    return Image.composite(image, blurred, mask)


def _edits(image: Image.Image, dice: random.Random) -> dict[str, bytes]:
    wide, high = image.size
    left, top = int(dice.uniform(0.02, 0.18) * wide), int(dice.uniform(0.02, 0.18) * high)
    angle, edge = dice.choice((-1, 1)) * dice.uniform(0.8, 4), int(0.09 * min(wide, high))
    turned = image.rotate(angle, Image.Resampling.BICUBIC).crop((edge, edge, wide - edge, high - edge))
    cut = image.crop((left, top, left + int(wide * 0.8), top + int(high * 0.8)))
    toned = ImageEnhance.Contrast(ImageEnhance.Brightness(image).enhance(1.25)).enhance(1.25)
    small_cut = cut.resize((1200, round(1200 * cut.height / cut.width)), Image.Resampling.LANCZOS)
    return {
        "edit saved again": _jpeg(image, 75),
        "edit brighter": _jpeg(toned, 88),
        "edit cropped": _jpeg(cut, 88),
        "edit straightened": _jpeg(turned, 88),
        "edit cropped brighter small": _jpeg(ImageEnhance.Brightness(small_cut).enhance(1.3), 75),
        "edit portrait": _jpeg(_portrait(image, dice), 90),
        "edit portrait cropped": _jpeg(_portrait(cut, dice), 88),
    }


def judge_edits(job: tuple[str, str]) -> list[dict]:
    path, seed = job
    try:
        content = Path(path).read_bytes()
        image = _upright(content)
    except (OSError, NotJudged):
        return []
    return [
        {"kind": kind, "one": path, "other": "(made here)"} | judge(content, copy)
        for kind, copy in _edits(image, random.Random(seed)).items()
    ]


# ---------------------------------------------------------------- the list
def read_groups(path: Path) -> list[list]:
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = conn.execute(_load_sql(LOOK_ALIKES)).fetchall()
        skipped = _live_photos(conn.execute(_SKIPPED_LIVE_SQL))
    except sqlite3.OperationalError:
        sys.exit("The list is of an older version. Open it once in the app, then try again.")
    finally:
        conn.close()
    groups = defaultdict(list)
    for record in _records(rows, skipped):
        if record.group_number >= 0:
            groups[record.group_number].append(record)
    return list(groups.values())


def _still(record) -> bool:
    return not is_video(record.file_path) and not _is_raw_path(record.file_path)


def _larger_first(one, two) -> tuple[str, str]:
    def size(record):
        area = (record.pixel_width or 0) * (record.pixel_height or 0)
        return area, record.shot_date is not None, record.file_size_bytes or 0

    return (one.file_path, two.file_path) if size(one) >= size(two) else (two.file_path, one.file_path)


class Open:
    """An open file of a group, and its pairs with the files that stay and look like it."""

    def __init__(self, record, staying: list) -> None:
        self.path = record.file_path
        self.kind = "unsure copy" if record.action == "EXACT" else "same moment" if record.shot_date else "no date"
        self.can_be_judged = _still(record) and all(_still(other) for other in staying)
        self.pairs = [_larger_first(record, other) for other in staying]


def open_of(records: list) -> list[Open] | None:
    """The files that a group asks about and the suggestion does not settle, or None."""
    plan = _suggestions(records)
    deletes = {path for path, what in plan.items() if what == "delete"}
    captures = _live_captures(records)
    clips = {r.file_path for r in records if r.content_identifier in captures and is_video(r.file_path)}
    levels = open_files(records, deletes, clips)
    if not levels or is_settled_by(deletes, levels) or all(r.group_handled for r in records):
        return None
    ranked = sorted(records, key=lambda r: (-(r.score or 0), r.file_path))
    return [
        Open(record, [
            other for other in ranked
            if other is not record and other.file_path not in deletes and other.file_path not in clips
            and other.content_group_id == record.content_group_id
        ])
        for record in records
        if record.file_path in levels and record.file_path not in deletes
    ]


def read_judged(path: Path) -> set[tuple[str, str]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return {(row["one"], row["other"]) for row in rows if row["verdict"] != "not judged"}


def known_pairs(groups: list[list], dice: random.Random) -> list[tuple[str, str, str]]:
    shots, small = [], []
    for records in groups:
        stills = [record for record in records if _still(record)]
        for one, two in combinations(stills[:12], 2):
            if one.content_group_id == two.content_group_id and one.shot_date and two.shot_date:
                near = abs((one.shot_date - two.shot_date).total_seconds()) <= 2
                if near and differ_below_a_second(one.shot_subsec, two.shot_subsec):
                    shots.append(("known two shots", *_larger_first(one, two)))
        keepers = {path for path, what in _suggestions(records).items() if what == "keep"}
        for record in stills:
            kept = [r for r in stills if r.file_path in keepers and r.content_group_id == record.content_group_id]
            if record.reason == SMALLER_COPY_REASON and kept:
                small.append(("known smaller copy", *_larger_first(kept[0], record)))
    return [pair for pairs in (shots, small) for pair in dice.sample(pairs, min(SAMPLE, len(pairs)))]


# ---------------------------------------------------------------- what is printed
def _spread(values: list[float]) -> str:
    if not values:
        return "-"
    return " ".join(f"{q:.3f}" for q in np.quantile(values, [0, 0.1, 0.25, 0.5, 0.75, 0.9, 1]))


def report(found: list[dict], outcome: Counter, open_groups: int, seconds: float) -> None:
    print("\nSpreads are: least, 10 %, 25 %, half, 75 %, 90 %, most")
    for kind in sorted({row["kind"] for row in found}):
        rows = [row for row in found if row["kind"] == kind]
        said = Counter(row["verdict"] for row in rows)
        print(f"\n[{kind}] {len(rows)} pairs: {dict(said)}")
        if said["not judged"]:
            print(f"  not judged because: {dict(Counter(row['why'] for row in rows if 'why' in row))}")
        held = sum(row.get("held back", False) for row in rows)
        print(f"  moved by the first look, held back by the second: {held}")
        for value in ("fields", "points", "far90", "still", "evidence"):
            print(f"  {value}: {_spread([row[value] for row in rows if value in row])}")
    print(f"\n[groups] {open_groups} looked at")
    for name, count in sorted(outcome.items()):
        print(f"  {name}: {count}")
    print(f"  seconds for one pair: {_spread([row['seconds'] for row in found])}")
    print(f"  the whole run: {seconds / 60:.1f} minutes")


def outcome_of(files: list[Open], said: dict[tuple[str, str], str]) -> str:
    """Whether a group would ask nothing any more: every open file must be another shot
    than each file that stays and looks like it."""
    answered = [
        file.can_be_judged and 0 < len(file.pairs) <= STAYING_MAX
        and all(said[pair] == "two shots" for pair in file.pairs)
        for file in files
    ]
    kinds = " and ".join(sorted({file.kind for file in files}))
    return f"{kinds}: " + ("settled" if all(answered) else "part of it" if any(answered) else "still asks")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("list", type=Path)
    parser.add_argument("result", type=Path)
    parser.add_argument("--groups", type=int, help="look at so many of the open groups only, drawn at random")
    parser.add_argument("--known", type=float, default=1.0, help="share of the pairs with a known answer (0 to 1)")
    parser.add_argument("--seen", type=Path, help="result file of an earlier run: its pairs are counted apart")
    parser.add_argument("--workers", type=int, default=3)
    options = parser.parse_args()
    if any((folder / ".git").exists() for folder in options.result.resolve().parents):
        sys.exit("The result holds real paths: write it to a place outside any checkout.")
    if options.result.exists():
        sys.exit("The result file exists already.")
    started, dice = time.monotonic(), random.Random(20261228)
    groups = read_groups(options.list)
    asking = [files for files in map(open_of, groups) if files is not None]
    print(f"{len(groups)} groups, {len(asking)} ask and have no full suggestion")
    print("  open files:", dict(Counter(file.kind for files in asking for file in files)))
    dice.shuffle(asking)
    asking = asking[: options.groups]

    judged_before = read_judged(options.seen) if options.seen else set()
    jobs, seen, beside = [], set(), 0
    for files in asking:
        for file in files:
            if not file.can_be_judged or not file.pairs:
                beside += 1
                continue
            for pair in file.pairs[:STAYING_MAX]:
                if pair not in seen:
                    seen.add(pair)
                    jobs.append((file.kind + (" (seen before)" if pair in judged_before else ""), *pair))
    known = known_pairs(groups, dice)
    cameras = [r.file_path for records in groups for r in records if _still(r) and r.shot_date and r.shot_subsec]
    edited = dice.sample(sorted(cameras), min(EDITED, len(cameras)))
    known = known[: round(len(known) * options.known)] if options.known < 1 else known
    edited = edited[: round(len(edited) * options.known)]
    dice.shuffle(jobs)
    print(f"{beside} open files are not compared: a video or RAW, beside one, or alone")
    print(f"{len(jobs)} open pairs, {len(known)} known pairs, {len(edited)} photos to edit")

    found: list[dict] = []
    with options.result.open("x", encoding="utf-8") as out, ProcessPoolExecutor(options.workers) as pool:
        def take(rows: list[dict]) -> None:
            for row in rows:
                found.append(row)
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()

        total = len(jobs) + len(known) + len(edited)
        try:
            # The known pairs first: they say whether the rest can be believed.
            edits = pool.map(judge_edits, [(path, str(number)) for number, path in enumerate(edited)])
            pairs = ([row] for row in pool.map(judge_files, known + jobs))
            for done, rows in enumerate(chain(edits, pairs), 1):
                take(rows)
                if done % 25 == 0 or done == total:
                    print(f"  {done} of {total}, {(time.monotonic() - started) / 60:.1f} minutes", flush=True)
        except KeyboardInterrupt:
            print("Cut off. What follows is about the pairs that are done.")
            pool.shutdown(wait=False, cancel_futures=True)
    said = {(row["one"], row["other"]): row["verdict"] for row in found}
    looked_at = [files for files in asking if all(p in said for f in files if f.can_be_judged for p in f.pairs[:STAYING_MAX])]
    outcome = Counter(outcome_of(files, said) for files in looked_at)
    report(found, outcome, len(looked_at), time.monotonic() - started)


if __name__ == "__main__":
    main()
