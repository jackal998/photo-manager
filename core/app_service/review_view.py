"""Headless display derivation for the duplicate-review manifest.

Derives the per-row similarity and the Ref winner for each duplicate
group, and returns structured kinds rather than translated strings so the
client renders its own labels.

This module must stay headless — it runs in the FastAPI process, which has
no display.
"""

from __future__ import annotations

import functools
import math
import os
import urllib.parse
import zlib
from datetime import datetime
from typing import Any

from core.services.auto_select import best_copy_plan, row_confidence_level
from core.services import group_question
from core.services.group_question import (
    has_other_moments,
    is_recording,
    is_settled_by,
    least_sure,
    open_files,
)
from scanner.dedup import BURST_PREFIX
from scanner.media import is_video as _is_video
from scanner.phash_distance import hamming_distance as _phash_hamming

# ---------------------------------------------------------------------------
# Action-sort priorities — verbatim from tree_model_builder._ACTION_SORT.
# Ref tier == 1; missing key → 1 (treated as Ref tier).
# ---------------------------------------------------------------------------
_ACTION_SORT: dict[str, int] = {
    "KEEP": 1,
    "UNDATED": 1,
    "": 1,
    "EXACT": 2,
    "REVIEW_DUPLICATE": 3,
}


def pick_ref_winner(items_list: list[Any]) -> Any | None:
    """Return the item that should carry the 'Ref' label within its group.

    Verbatim port of tree_model_builder._pick_ref_winner:
    - Only considers Ref-tier items (priority == 1).
    - Tie-break key: (priority, -(score or -inf), str(file_path)).
    - Returns None if no Ref-tier item exists.

    Also called at the end of a scan with manifest rows (their path is
    ``source_path``), so the Ref a similarity number is measured against is
    the one this function shows later.
    """
    best_item: Any | None = None
    best_key: tuple | None = None
    for it in items_list:
        action = getattr(it, "action", "") or ""
        priority = _ACTION_SORT.get(action, 1)
        if priority != 1:
            continue  # not Ref-tier — skip
        score = getattr(it, "score", None)
        score_key = -(score if score is not None else -math.inf)
        path_key = str(getattr(it, "file_path", None) or getattr(it, "source_path", ""))
        key = (priority, score_key, path_key)
        if best_key is None or key < best_key:
            best_key = key
            best_item = it
    return best_item


def compute_similarity(
    action: str,
    record: Any,
    is_ref_winner: bool,
    ref_phash: str | None,
) -> dict[str, Any]:
    """Return structured similarity for a file row.

    Verbatim port of tree_model_builder._file_similarity, returning
    {"kind": str, "percent": int|None} instead of a localised string.

    Kinds:
      "percent"    — EXACT (100%) or REVIEW_DUPLICATE (computed %)
      "ref"        — this row is the Ref winner
      "passenger"  — Ref-tier non-winner with a computable pHash distance (starred)
      "near_dup"   — REVIEW_DUPLICATE with no usable pHash; also a video that shows
                     the recording of the Ref in another file (``_build_file_row``)
      "none"       — Ref-tier non-winner with no usable pHash (bare "—")
    """
    if action == "EXACT":
        return {"kind": "percent", "percent": 100}

    if action == "REVIEW_DUPLICATE":
        record_phash = getattr(record, "phash", None)
        recomputed = _phash_hamming(ref_phash, record_phash)
        if recomputed is not None:
            return {"kind": "percent", "percent": round((64 - recomputed) / 64 * 100)}
        stored = getattr(record, "hamming_distance", None)
        if stored is not None:
            return {"kind": "percent", "percent": round((64 - stored) / 64 * 100)}
        return {"kind": "near_dup", "percent": None}

    if is_ref_winner:
        return {"kind": "ref", "percent": None}

    # Ref-tier passenger: show similarity to the displayed Ref with a star,
    # matching tree_model_builder's #536 Direction A behaviour.
    record_phash = getattr(record, "phash", None)
    vs_ref = _phash_hamming(ref_phash, record_phash)
    if vs_ref is not None:
        return {"kind": "passenger", "percent": round((64 - vs_ref) / 64 * 100)}
    return {"kind": "none", "percent": None}


def measured_similarity(action: str, record: Any, is_ref_winner: bool, ref_gone: bool) -> dict[str, Any]:
    """Structured similarity for a row of a group the scan measured (at
    least one of its rows carries a stored ``similarity``).

    The stored number says how alike the row and the Ref look; it was taken
    against the Ref the scan saw. ``ref_gone`` means the row now shown as
    Ref is not that picture (see :func:`_measured_ref_gone`), so no stored
    number describes the rows against it: every row shows a dash. A row
    without a stored number (video, a picture that did not decode) shows a
    dash too.
    """
    if is_ref_winner:
        return {"kind": "ref", "percent": None}
    stored = getattr(record, "similarity", None)
    if ref_gone or stored is None:
        return {"kind": "none", "percent": None}
    kind = "percent" if action in ("EXACT", "REVIEW_DUPLICATE") else "passenger"
    return {"kind": kind, "percent": stored}


def _measured_ref_gone(ref: Any | None) -> bool:
    """True when the row shown as Ref is not the picture a measured group's
    numbers were taken against.

    The scan stores 100 on the Ref it measured against and on rows with
    that Ref's own bytes, and at most 99 on anything else. So a shown Ref
    carrying 100 is that picture, byte for byte, and every stored number is
    valid against it. No Ref at all, or a Ref with another value or none
    (the measured Ref was deleted or removed, or a rescore moved the pick),
    means the numbers describe a picture that is no longer the reference.
    """
    return ref is None or getattr(ref, "similarity", None) != 100


def _normalize_decision(user_decision: str) -> str:
    """Map legacy 'keep' → '' (canonical undecided); pass all other values through."""
    if user_decision == "keep":
        return ""
    return user_decision


def _datetime_to_iso(dt: datetime | None) -> str | None:
    """Return ISO 8601 string or None."""
    if dt is None:
        return None
    return dt.isoformat()


def _name_of(path: str) -> str:
    """os.path.basename does the same; for 25,000 files it takes five times as long."""
    return path[max(path.rfind("/"), path.rfind(os.sep)) + 1 :]


@functools.lru_cache(maxsize=4096)
def _quoted(folder: str) -> str:
    return urllib.parse.quote(folder, safe="")


def _thumbnail_url(path: str) -> str:
    """Build the /api/image thumbnail URL for a file.

    Folder and name are quoted apart, so that a folder is quoted once for all its files.
    A video has another address than before it had a picture: the browser keeps an answer for a
    day, and that was an icon.
    """
    name = _name_of(path)
    folder = path[: len(path) - len(name)]
    return f"/api/image?path={_quoted(folder)}{urllib.parse.quote(name, safe='')}&size=512{'&still=1' if _is_video(name) else ''}"


def _build_file_row(
    record: Any,
    is_ref_winner: bool,
    ref_phash: str | None,
    measured: bool = False,
    ref_gone: bool = False,
    other_picture: bool = False,
    same_file: bool = False,
    suggestion: str | None = None,
    live_capture: str | None = None,
    photo_skipped: bool = False,
    ref_is_recording: bool = False,
    still: str | None = None,
    open_level: str | None = None,
) -> dict[str, Any]:
    """Build a FileRow dict for one PhotoRecord. ``still``: the photo of the Live Photo whose
    clip this is; its small picture is there at once, and one of the clip has to be made.
    ``open_level``: what the user has to decide about it (``open_files``). The window asks
    only when a row says so too."""
    action = record.action or ""
    raw_decision = record.user_decision or ""
    file_path = record.file_path
    reason = record.reason or ""
    name = _name_of(file_path)
    video = _is_video(name)
    # The verdict of a row that a burst put next to another picture's Ref is about a
    # copy of its own picture. Its relation to the Ref is only the group, so it must
    # not read as a copy of it (badge, delete confirmation).
    ref_action = "" if other_picture else action
    similarity = (
        measured_similarity(ref_action, record, is_ref_winner, ref_gone)
        if measured
        else compute_similarity(ref_action, record, is_ref_winner, ref_phash)
    )
    if ref_is_recording and other_picture and is_recording(record):
        # Only the look of the recording joins two videos that are no clips of a Live Photo
        # (GROUPING 26). No number says how alike they are.
        similarity = {"kind": "near_dup", "percent": None}

    return {
        "file_path": file_path,
        "basename": name,
        "folder": record.folder_path,
        "action": action,
        "user_decision": _normalize_decision(raw_decision),
        "is_locked": record.is_locked,
        "is_ref_winner": is_ref_winner,
        "similarity": similarity,
        "score": record.score,
        # #680 — the per-dimension signals the composite ``score`` is built
        # from, so the web QA harness can assert extraction→scoring→storage
        # wiring per dimension instead of only through the aggregate.
        # Nullability mirrors the manifest columns (core.models.PhotoRecord):
        # exif_tag_count may be null (census pass did not run); the other two
        # are NOT NULL in SQLite and so are always a bool here. They are
        # populated by extraction, not by scoring, so a row with score=null
        # still carries real values. Passed through unconverted, like every
        # other field above: SQLite's INTEGER 0/1 becomes a real bool at the
        # single construction site, manifest_repository._photo_record, which
        # test_scoring_signals_load_from_db_into_photo_record pins.
        "exif_tag_count": record.exif_tag_count,
        "gps_present": record.gps_present,
        "xmp_derived": record.xmp_derived,
        "file_size_bytes": record.file_size_bytes,
        "pixel_width": record.pixel_width,
        "pixel_height": record.pixel_height,
        "shot_date": _datetime_to_iso(record.shot_date),
        "creation_date": _datetime_to_iso(record.creation_date),
        "phash": record.phash,
        "hamming_distance": record.hamming_distance,
        "thumbnail_url": _thumbnail_url(still or file_path),
        "media_type": "video" if video else "image",
        # #1047 — why the row is grouped and how sure the classifier is. The
        # burst flag is derived here from the scanner's own prefix so the web
        # client never copies an English string.
        "reason": reason,
        "match_confidence": record.match_confidence,
        # PR-3 — the threshold level ("high" | "medium" | "low" | None), which
        # adds the classifier-action medium tier that match_confidence lacks.
        "confidence_level": open_level or row_confidence_level(record),
        "keep_all": reason.startswith(BURST_PREFIX),
        # GROUPING 20. A video is never a burst frame: a Live clip came with its still.
        "burst_joined": other_picture and not video,
        "same_file_as_ref": same_file,
        "suggestion": suggestion,
        "live_capture": live_capture,
        "photo_skipped": photo_skipped,
    }


def _same_file(record: Any, ref: Any | None) -> bool:
    """True for a row whose file has the same bytes as the Ref shown now.

    Read from the file hash. The EXACT action does not say it (the app also gives it
    to another file with the same picture), and neither does 100 % in a manifest from
    before the measured similarity."""
    if ref is None or record is ref:
        return False
    file_hash = getattr(record, "source_hash", None)
    return bool(file_hash) and file_hash == getattr(ref, "source_hash", None)


def _other_picture(record: Any, ref: Any | None) -> bool:
    """True for a row that is another picture than the Ref, in a group that a
    burst, a moved camera or one recording joined (GROUPING 20 to 22 and 26).
    ``content_group_id`` is set only in such a group, and copies of one picture share it. Without a Ref there is nothing to differ
    from, so no row is marked."""
    picture = getattr(record, "content_group_id", None)
    return (
        ref is not None
        and picture is not None
        and picture != getattr(ref, "content_group_id", None)
    )


def _suggestions(items: list[Any]) -> dict[str, str]:
    """What "Keep best" would do to this group: path to "keep" or "delete". A file it
    leaves alone is absent.

    So is a file that the user kept when it was in a group of its own, in a stricter way
    of grouping: that answer stands as long as the whole has not been decided.
    """
    keepers, deletes = best_copy_plan(items)
    plan = {**dict.fromkeys(deletes, "delete"), **dict.fromkeys(keepers, "keep")}
    for record in items:
        # Its photo stays on the disk, and must not lose its clip (R-REVIEW-7).
        if getattr(record, "photo_skipped", False) and plan.get(record.file_path) == "delete":
            del plan[record.file_path]
    if any(not getattr(record, "group_handled", False) for record in items):
        for record in items:
            is_kept = getattr(record, "group_handled", False) and record.user_decision != "delete"
            if is_kept and plan.get(record.file_path) == "delete":
                del plan[record.file_path]
    return plan


def _live_captures(items: list[Any]) -> set[str]:
    """The content identifiers that both a still and a video of this group carry:
    the group holds that Live Photo's picture and its motion."""
    named = [record for record in items if getattr(record, "content_identifier", None)]
    if len(named) < 2:
        return set()
    kinds = {(record.content_identifier, _is_video(record.file_path)) for record in named}
    return {capture for capture, video in kinds if video and (capture, False) in kinds}


def _live_clips(items: list[Any], captures: set[str]) -> set[str]:
    """The videos of these Live Photos. They go with their photo."""
    return {
        record.file_path
        for record in (items if captures else ())
        if record.content_identifier in captures and _is_video(record.file_path)
    }


def _stills(items: list[Any]) -> dict[str, str]:
    """A photo for each capture."""
    return {
        record.content_identifier: record.file_path
        for record in items
        if record.content_identifier and not _is_video(record.file_path)
    }


def pairs_in_question(items: list[Any]) -> list[tuple[Any, Any]]:
    """``group_question.pairs_in_question`` for a group as the review shows it."""
    deletes = {path for path, what in _suggestions(items).items() if what == "delete"}
    return group_question.pairs_in_question(items, deletes, _live_clips(items, _live_captures(items)))


def file_state(record: Any) -> dict[str, Any]:
    """The mark and the lock of one file, as a window shows them."""
    return {
        "file_path": record.file_path,
        "decision": _normalize_decision(record.user_decision or ""),
        "locked": record.is_locked,
    }


def list_state(groups: list[Any]) -> int:
    """What a list says, in one number: which files are together, their decisions and
    locks, and which groups the user has decided.

    A window sends the number of the list it shows (frontend/src/lib/listState.ts).
    """
    lines: list[str] = []
    for group in groups:
        lines.append(f"{group.group_number}\t{int(group.is_handled)}")
        lines += [
            f"{item.file_path}\t{_normalize_decision(item.user_decision or '')}\t{int(item.is_locked)}"
            for item in group.items
        ]
    return zlib.crc32("\n".join(lines).encode("utf-8", "replace"))


def serialize_groups(groups: list[Any]) -> list[dict[str, Any]]:
    """Serialize a list of PhotoGroup objects into API dicts.

    Preserves item order as given — MainVM already produces correctly
    ordered groups (score-DESC within each group).

    A file that is in no group of the list (PhotoGroup.is_listed) comes too, as a group
    of one with a number below zero: the window counts and names it with the others that
    Execute deletes.
    """
    result: list[dict[str, Any]] = []
    # In a pass of its own: between the large rows below it takes twice as long.
    plans = [_suggestions(getattr(group, "items", []) or []) for group in groups]
    for group, suggestions in zip(groups, plans, strict=True):
        group_number = int(getattr(group, "group_number", 0) or 0)
        items_list = getattr(group, "items", []) or []

        ref = pick_ref_winner(items_list)
        ref_phash = getattr(ref, "phash", None) if ref is not None else None

        # A group the scan measured has a stored similarity on at least one
        # row; whether those numbers still apply depends on the row shown as
        # Ref (_measured_ref_gone).
        measured = any(getattr(r, "similarity", None) is not None for r in items_list)
        ref_gone = _measured_ref_gone(ref)
        live_captures = _live_captures(items_list)
        deletes = {path for path, what in suggestions.items() if what == "delete"}
        live_clips = _live_clips(items_list, live_captures)
        stills = _stills(items_list) if live_clips else {}

        open_levels = open_files(items_list, deletes, live_clips)
        file_rows = [
            _build_file_row(
                record, record is ref, ref_phash, measured, ref_gone,
                _other_picture(record, ref), _same_file(record, ref),
                suggestions.get(record.file_path),
                record.content_identifier if live_captures and record.content_identifier in live_captures else None,
                getattr(record, "photo_skipped", False),
                ref is not None and is_recording(ref),
                stills.get(record.content_identifier) if record.file_path in live_clips else None,
                None if record is ref else open_levels.get(record.file_path),
            )
            for record in items_list
        ]

        result.append({
            "group_number": group_number,
            "member_count": len(items_list),
            "handled": group.is_handled,
            "question": least_sure(open_levels),
            "suggestion_settles": is_settled_by(deletes, open_levels),
            "other_moments": has_other_moments(items_list, deletes, live_clips),
            "items": file_rows,
        })

    return result
