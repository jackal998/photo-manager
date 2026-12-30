"""Auto-select helper used by the scan pipeline (photo-manager#212).

When the scan's "Auto select after scan" option is on, the pipeline calls
:func:`top_score_path_per_group` immediately after scoring and before
writing the manifest. The set it returns is the keepers — one row per
duplicate group, picked by highest :attr:`score`.

The helper is shape-agnostic: it duck-types on ``group_id`` /
``source_path`` / ``score``, so the same function would work on
``PhotoRecord`` (where the corresponding attributes are
``group_id`` / ``file_path`` / ``score``) if a future caller adapts the
attribute names. The current production caller is
``core.app_service.scan_runner.run_pipeline`` operating on
``scanner.dedup.ManifestRow``.

Tie-break and None-handling match ``select_paths_top_n`` in
``core.app_service.action_resolve`` so behaviour is consistent between
the manual "Top 1 by score" rule the user triggers from the selection
UI and the automatic version triggered here:

* ``score is None`` rows are excluded from ranking entirely.
  Isolated rows (``group_id is None``) AND Live Photo MOV passengers
  both have ``score=None`` per the scoring rules.
* Ties break by ``source_path`` ascending so the keeper is stable
  across re-runs of the same scan.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from itertools import groupby, pairwise
import math
import os
from types import SimpleNamespace
from typing import Callable, Collection, Iterable

from core.services.auto_select_rules import LEGACY_RULES, RuleToggles
from core.services.live_photo import content_identifier, live_photo_stills
from infrastructure.copies_facts import SAME_FILE, SAME_PHOTO, SMALLER, Copy
from scanner.facts import held_by
from scanner.media import RAW_EXTENSIONS, is_video

# #824 — extensions the scanner types as ``raw``. This is
# ``scanner.media.RAW_EXTENSIONS`` PLUS ``.tif`` / ``.tiff``, which
# ``scanner.media.get_file_type``'s table maps to ``"raw"`` even though
# ``LOSSY_EXTENSIONS`` also lists them; the dedup engine's ``file_type`` is
# what decides complementary-vs-format-duplicate, so match that table.
# Extension-only on purpose: neither ``ManifestRow`` nor ``PhotoRecord``
# carries ``file_type``, and a magic-byte-retyped file (a Takeout JPEG named
# ``.DNG``) only makes this guard MORE conservative — the safe direction for
# something that gates auto-DELETE.
_RAW_SUFFIXES = RAW_EXTENSIONS | {".tif", ".tiff"}


def _is_raw_path(source_path: str) -> bool:
    return os.path.splitext(source_path)[1].lower() in _RAW_SUFFIXES


def build_auto_select_writes(
    keepers: set[str],
    non_keepers_for_delete: set[str] | None = None,
    *,
    lock_keepers: bool = True,
) -> tuple[dict[str, str], dict[str, bool]]:
    """Build the ``(decisions, lock_states)`` write-sets for the post-scan
    auto-select pass. Pure — no I/O, no schema access.

    #651 — so ``scanner.manifest.write_manifest`` can fold the SAME
    write-set into the manifest's own tmp connection (closing the
    incoherence window where a crash between the manifest write and a
    separate auto-select write left keepers unlocked). The separate
    post-write apply was removed in A5.

    The canonical stored value for "keep" is the **empty string** —
    matches what ``settable_decisions()`` returns and what the right-
    click "Set Action → keep" path writes. Earlier versions wrote the
    literal ``"keep"`` string which then leaked into the tree's Action
    column as raw text instead of an empty cell (#425). The lock badge
    in COL_LOCK is what signals the user that a row was locked as the
    keeper; the scan path no longer locks (PR-3), so it passes
    ``lock_keepers=False``.

    Args:
        keepers: Paths of the per-group top-scored rows from
            :func:`top_score_path_per_group`. Each receives
            ``user_decision=""``, and ``is_locked=1`` when
            ``lock_keepers`` is true.
        non_keepers_for_delete: Paths to receive
            ``user_decision='delete'``. ``None`` (the default) leaves
            non-keepers' decision untouched — that's the non-aggressive
            behaviour. Pass an empty set or ``None`` interchangeably;
            both skip the delete writes.
        lock_keepers: When false, ``lock_states`` is empty and no
            keeper is locked (PR-3: the scan path stamps without a
            lock). Default true keeps the user-invoked best-copy lock.

    Returns:
        ``(decisions, lock_states)`` — ``decisions`` maps
        ``source_path -> user_decision``; ``lock_states`` maps
        ``source_path -> True`` for every keeper (empty when
        ``lock_keepers`` is false).
    """
    # #425 — was {p: "keep" ...} which leaked as raw "keep" text in the
    # tree's Action column. "" is the canonical keep state per
    # settable_decisions(); the lock badge in COL_LOCK is the user-
    # visible signal that the row was locked as the keeper.
    decisions: dict[str, str] = {p: "" for p in keepers}
    if non_keepers_for_delete:
        decisions.update({p: "delete" for p in non_keepers_for_delete})
    lock_states: dict[str, bool] = (
        {p: True for p in keepers} if lock_keepers else {}
    )
    return decisions, lock_states


def top_n_paths(
    ranked: Iterable[tuple[float, str]], n: int, order: str
) -> list[str]:
    """Return the paths of the top (or bottom) ``n`` of ONE group's
    ``(value, path)`` pairs.

    #778 — the single home of the top-N-by-score ranking rule. Both
    surfaces that pick "the best copy in this group" call it:

    * :func:`top_score_path_per_group` (``n=1``, ``order="desc"``) — the
      post-scan auto-select and "Keep best" (:func:`best_copy_plan`).
    * ``core.app_service.action_resolve.select_paths_top_n`` — the
      ``__top_n__:`` pattern behind ``POST /api/action/bulk-decide``.

    Previously each had its own copy of the rule, so a scoring-semantics
    change (e.g. the #187 two-tier scorer) had to be applied twice and a
    miss produced a DIFFERENT keeper on one surface than the other.
    ``tests/test_topn_keeper_parity.py`` pins the two against each other.

    The sort key is total: ties on ``value`` break on ``path``, and paths
    within a group are unique, so the result never depends on input order
    (#792 — a nondeterministic tie-break in dedup; do not reintroduce one).

    Args:
        ranked: ``(value, path)`` pairs for a single group. Callers filter
            out unrankable records (``value is None``) BEFORE calling —
            what counts as unrankable differs per surface.
        n: How many to take. ``n <= 0`` yields ``[]``. A group with fewer
            than ``n`` pairs yields all of them.
        order: ``"desc"`` takes the LARGEST values (the keepers),
            ``"asc"`` the smallest (the deletables). Any other value
            yields ``[]``.

    Returns:
        Paths in selection order — value-ranked, then path-ascending
        within each equal-value bucket.
    """
    if n <= 0 or order not in ("asc", "desc"):
        return []
    # Sort ascending by (value, path), then for desc reverse and restore the
    # ascending path tiebreak within each equal-value bucket. Equivalent to a
    # (-value, path) key for every real score, but kept in this exact form
    # because it is the ordering users' saved "Top N" rules were built
    # against — see select_paths_top_n in core.app_service.action_resolve.
    ordered = sorted(ranked, key=lambda t: (t[0], t[1]))
    if order == "desc":
        ordered.reverse()
        fixed: list[tuple[float, str]] = []
        for _val, grp in groupby(ordered, key=lambda t: t[0]):
            fixed.extend(sorted(grp, key=lambda t: t[1]))
        ordered = fixed
    return [path for _val, path in ordered[:n]]


def top_score_path_per_group(rows: Iterable) -> set[str]:
    """Return source_paths of the top-scoring row in each duplicate group.

    For each distinct non-None ``group_id``, picks the row with the
    highest ``score`` and adds its ``source_path`` to the returned set.
    Rows with ``score is None`` are excluded from ranking; if a group
    has no scored rows at all, no path is contributed for that group.
    Isolated rows (``group_id is None``) are ignored — auto-select only
    operates on grouped duplicates.

    Args:
        rows: Iterable of objects exposing ``group_id`` (``str | None``),
            ``source_path`` (``str``), and ``score`` (``float | None``).
            ``scanner.dedup.ManifestRow`` is the production shape.

    Returns:
        Set of ``source_path`` strings. Empty if no group had any scored
        row.
    """
    by_group: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for row in rows:
        if row.group_id is None or row.score is None:
            continue
        by_group[row.group_id].append((row.score, row.source_path))

    keepers: set[str] = set()
    for ranked in by_group.values():
        # #778 — one shared ranking rule (highest score, ties by earliest
        # path) instead of a second private copy of it.
        keepers.update(top_n_paths(ranked, 1, "desc"))
    return keepers


# #536 — the only actions the classifier assigns when it has POSITIVELY
# identified a row as a duplicate. Aggressive auto-delete is restricted to
# these: a row carrying any OTHER (Ref-tier "" / KEEP / UNDATED) action was
# never asserted to be a duplicate of anything. Such a row can still land in a
# duplicate group via the unconditional, filename-based pair edge
# (`scanner/dedup.py::_collect_pair_edges` — RAW+JPG / HEIC+JPG same-stem, Live
# Photo) where it renders as the "—" passenger; it carries a real score but
# ``match_confidence=None``, so the #517 ``!= "low"`` guard alone let it through
# and a complementary ORIGINAL could be auto-marked for deletion. An allowlist
# (not a Ref-tier denylist) is deliberate: any future non-duplicate action is
# excluded by default — fail-safe.
_DUPLICATE_ACTIONS = frozenset({"EXACT", "REVIEW_DUPLICATE"})

# The reason of a REVIEW_DUPLICATE that was compared with the kept file in full detail
# and looks like it, only smaller (core/app_service/small_copy_pass.py).
SMALLER_COPY_REASON = "looks like a smaller copy of the kept picture"
# The reason of a REVIEW_DUPLICATE that was decoded in full and equals the kept file in
# every pixel (core/app_service/same_pixels_pass.py).
SAME_PIXELS_REASON = "the very same picture as the kept file"
_LOOKED_AT_REASONS = frozenset({SMALLER_COPY_REASON, SAME_PIXELS_REASON})

# PR-3 — the confidence threshold ("confirm below"). The setting names the
# lowest level auto-select decides on alone: a group with any row below it
# is "needs your look" and gets no keeper stamp. ``"high"`` is the default
# (the safe direction for deletes, #1047).
CONFIRM_BELOW_CHOICES: tuple[str, ...] = ("high", "medium")
DEFAULT_CONFIRM_BELOW = "high"
_LEVEL_RANK: dict[str, int] = {"low": 0, "medium": 1, "high": 2}


def resolve_confirm_below(value: object) -> str:
    """Return ``value`` when it is a known threshold, else the default.

    An unset or junk stored value resolves to ``"high"`` so a bad settings
    file can never silently widen what auto-select decides on.
    """
    if isinstance(value, str) and value in CONFIRM_BELOW_CHOICES:
        return value
    return DEFAULT_CONFIRM_BELOW


def row_confidence_level(row: object) -> str | None:
    """Return the decision-confidence level of one manifest row.

    Duck-typed on ``action`` / ``match_confidence``; checked in order:

    * ``match_confidence == "low"`` -> ``"low"``
    * ``action == "REVIEW_DUPLICATE"`` -> ``"medium"`` (pixels differ, so
      the keeper pick is metadata-only)
    * ``action == "EXACT"`` or ``match_confidence == "high"`` -> ``"high"``
    * anything else (Ref-tier passenger, RAW+lossy pair, old shapes) ->
      ``None``, which is ignored by the threshold.
    """
    match_confidence = getattr(row, "match_confidence", None)
    action = getattr(row, "action", "")
    if match_confidence == "low":
        return "low"
    if action == "REVIEW_DUPLICATE":
        return "medium"
    if action == "EXACT" or match_confidence == "high":
        return "high"
    return None


def below_threshold(row: object, confirm_below: str) -> bool:
    """True when the row's level ranks under the threshold.

    A row with no level (``None``) is never below: it is ignored, not
    flagged. Ranks are low < medium < high.
    """
    level = row_confidence_level(row)
    if level is None:
        return False
    return _LEVEL_RANK[level] < _LEVEL_RANK[confirm_below]


def groups_needing_look(rows: Iterable, confirm_below: str) -> set[str]:
    """Return the ``group_id`` of every group holding a below-threshold row."""
    return {
        row.group_id
        for row in rows
        if row.group_id is not None and below_threshold(row, confirm_below)
    }


def _raw_displaced_keepers(rows: Iterable, keepers: set[str]) -> set[str]:
    """#824 — paths a RAW keeper must not be allowed to demote into the
    aggressive-delete set.

    Since #824 an exact-pHash RAW+lossy bucket draws a ``group_id`` edge, so a
    RAW can now merge into a component it was previously absent from. If that
    RAW outscores the incumbent, it takes keepership — and the lossy row that
    WAS the keeper loses the only protection it had. #536's action allowlist
    does not cover it: that row is often a genuine ``EXACT`` (a byte-identical
    sibling exists), which is exactly what makes it eligible once it stops
    being the keeper. Measured on the reviewer's trio: base delete-set ``[]`` →
    ``['/p/A.JPG']``, and "Keep best" wrote ``decision=delete`` on it.

    The rule is therefore the narrowest one that reproduces the pre-#824
    outcome: **when a group's keeper is a RAW, the row that would have been
    keeper among the group's non-RAW members stays protected too.** Same
    ``(-score, source_path)`` ordering :func:`top_score_path_per_group` uses,
    so "would have been keeper" is decided identically.

    Deliberately narrow — it does NOT spare every member of a RAW-containing
    group. A genuine duplicate that was never the keeper stays deletable, which
    is what ``tests/test_auto_select.py::TestNonKeepersForAggressiveDelete::
    test_ref_tier_passenger_excluded_from_aggressive_delete`` (#536, a RAW
    keeper with a real ``REVIEW_DUPLICATE`` peer) pins.
    """
    if not any(_is_raw_path(path) for path in keepers):
        return set()
    by_group: dict[str, list] = defaultdict(list)
    for row in rows:
        if row.group_id is None or row.score is None:
            continue
        by_group[row.group_id].append(row)

    protected: set[str] = set()
    for group_rows in by_group.values():
        keeper = next(
            (r for r in group_rows if r.source_path in keepers), None
        )
        if keeper is None or not _is_raw_path(keeper.source_path):
            continue
        lossy = [r for r in group_rows if not _is_raw_path(r.source_path)]
        if not lossy:
            continue
        lossy.sort(key=lambda r: (-r.score, r.source_path))
        protected.add(lossy[0].source_path)
    return protected


def _by_content_group(rows: Iterable) -> list:
    """GROUPING 20: the rows of burst-joined groups, regrouped by content.

    A burst group holds several pictures, each perhaps with copies. Rows of a
    group that content alone formed carry no ``content_group_id`` and are left
    out."""
    return [
        SimpleNamespace(
            group_id=row.content_group_id, source_path=row.source_path, score=row.score
        )
        for row in rows
        if getattr(row, "content_group_id", None) is not None
    ]


def _protected_rows(rows: list, keepers: set[str]) -> tuple[set[str], set[str]]:
    """Return ``(keepers, raw_protected)`` for the delete chain.

    In a burst-joined group the best row of every picture counts as a keeper too,
    and #824 is read per picture as well as per group. Without this, one keeper
    for the whole burst would let the best copy of every other frame be deleted
    in favour of a worse one."""
    pictures = _by_content_group(rows)
    if not pictures:  # no burst: the group is one picture
        return keepers, _raw_displaced_keepers(rows, keepers)
    picture_keepers = top_score_path_per_group(pictures)
    raw_protected = _raw_displaced_keepers(rows, keepers) | _raw_displaced_keepers(
        pictures, picture_keepers
    )
    return keepers | picture_keepers, raw_protected


# A file marked as its keeper's twin may be this many bytes larger. The fingerprint
# leaves only metadata to differ, so this is room for a rewritten text field; a file
# with much more metadata than its keeper stays for the user.
TWIN_EXTRA_BYTES_MAX = 4096


def _same_picture(row: object, keeper: object) -> bool:
    """True when ``row`` holds nothing that ``keeper`` does not hold too.

    Either the two files have the same bytes, or everything in them except their
    metadata is the same (``picture_digest``), the metadata of ``row`` was read,
    every date and place in it and all that people wrote is in ``keeper`` too, and ``row`` is not notably
    larger. "Has a place" would not do: some apps hand out a file with place 0, 0.
    Without an ``exif_tag_count`` nothing was read (no exiftool, or it failed on
    this file), so "no date, no place" would be a guess. Two videos may name their
    time differently: one in local time, one in UTC, or by its end. A row without
    these fields never matches."""
    source_hash = getattr(row, "source_hash", None)
    if source_hash and source_hash == getattr(keeper, "source_hash", None):
        return True
    going = getattr(row, "picture_digest", None)
    kept_one = getattr(keeper, "picture_digest", None)
    if going is None or kept_one is None or going.content != kept_one.content:
        return False
    if row.shot_date and row.shot_date != keeper.shot_date:
        if not (keeper.shot_date and is_video(row.source_path)):
            return False
    return _loses_no_fact(row, keeper)


def _holds_all_of(keeper: object, row: object) -> bool:
    """True when both files could be read, and every date and place in ``row`` and all that
    people wrote into it (ratings, keywords, names, captions) is in ``keeper`` too."""
    going = getattr(row, "picture_digest", None)
    kept_one = getattr(keeper, "picture_digest", None)
    return going is not None and kept_one is not None and held_by(kept_one.facts, going.facts)


def _loses_no_fact(row: object, keeper: object) -> bool:
    """True when the metadata of ``row`` was read, ``keeper`` holds all of it that must not
    be lost, and ``row`` is not notably larger."""
    if not _holds_all_of(keeper, row):
        return False
    if getattr(row, "exif_tag_count", None) is None:
        return False
    if row.shot_date and not keeper.shot_date:
        return False
    if getattr(row, "gps_present", 0) and not getattr(keeper, "gps_present", 0):
        return False
    size, kept = row.file_size_bytes, keeper.file_size_bytes
    return size is not None and kept is not None and size <= kept + TWIN_EXTRA_BYTES_MAX


def prefer_the_fuller_copy(rows: list) -> int:
    """Among files with the same picture data, let one that holds more take the place of the
    best one, when it also holds everything that one holds. Return how many did.

    More is all that must not be lost: what people wrote, dates, places, and in a video also
    what the app does not understand. Then the copy without the stars goes, instead of both staying. It is done to the score,
    once and before anything reads it: the scan, "Keep best" and the list all name the file
    with the highest one. A best one that the scan had called the original becomes the copy.
    Files of different pictures or qualities keep their order. When each of the two holds
    something that the other lacks, nothing changes. The clip of a Live Photo counts like a
    text: a photo that has it beside it comes before one without, and none comes first that
    lacks the clip of another one: that clip would be left without its photo."""
    groups: dict[str, list] = defaultdict(list)
    for row in rows:
        if row.group_id is not None and row.score is not None:
            groups[row.group_id].append(row)
    clips = _clips_beside(rows)
    changed = 0
    for group in groups.values():
        order = sorted(group, key=lambda row: (-row.score, row.source_path))
        alike: dict[tuple, list] = defaultdict(list)
        for row in order:
            if row.picture_digest is not None:
                kind = _is_raw_path(row.source_path)  # a RAW that stays protects a JPEG (#824)
                alike[row.content_group_id, kind, row.picture_digest.content].append(row)
        better = {}  # by the path of the file that gives way
        for files in alike.values():
            best = _fullest(files, clips)
            if best is not files[0]:
                better[files[0].source_path] = best
                _take_over(best, files[0])
        if better:
            for row in group:
                if row.duplicate_of in better and row is not better[row.duplicate_of]:
                    row.duplicate_of = better[row.duplicate_of].source_path
            moved = {row.source_path for row in better.values()}
            _score_in_order([
                one
                for row in order if row.source_path not in moved
                for one in ([better[row.source_path], row] if row.source_path in better else [row])
            ])
        changed += len(better)
    return changed


def _fullest(files: list, clips: dict[str, list]) -> object:
    """The one of ``files`` that is to stay; they show one picture, the best comes first."""
    first = best = files[0]
    needed = [clip for row in files for clip in clips.get(row.source_path, ())]
    if not needed and len({row.picture_digest.facts for row in files}) < 2:
        return first
    for row in files:
        if (
            (
                not _holds_all_of(best, row)
                or not _has_the_clips(row, best, clips, ())
            )
            and _same_picture(best, row)
            and _same_picture(first, row)
            and all(
                any(_same_picture(clip, own) for own in clips.get(row.source_path, ()))
                for clip in needed
            )
        ):
            best = row
    return best


def _clips_beside(rows: list) -> dict[str, list]:
    """The clips of each photo that is in a group, by its path: the videos with its content
    identifier in its folder, in any group or none. A video without such a photo goes by its
    name, when one of the two has no identifier. That is a guess, and good enough here, where
    it only makes files stay."""
    by_live: dict[tuple, list] = defaultdict(list)
    by_name: dict[str, list] = defaultdict(list)
    for row in rows:
        if is_video(row.source_path):
            by_live[os.path.dirname(row.source_path), content_identifier(row)].append(row)
            by_name[_path_without_suffix(row)].append(row)
    clips: dict[str, list] = defaultdict(list)
    if not by_name:
        return clips
    photos = [row for row in rows if not is_video(row.source_path)]
    paired = set()
    for photo in photos:
        key = os.path.dirname(photo.source_path), content_identifier(photo)
        if key[1] and key in by_live:
            paired.update(video.source_path for video in by_live[key])
            if photo.group_id is not None:
                clips[photo.source_path] += by_live[key]
    for photo in photos:
        for video in by_name.get(_path_without_suffix(photo), ()) if photo.group_id is not None else ():
            if video.source_path not in paired and not (content_identifier(photo) and content_identifier(video)):
                clips[photo.source_path].append(video)
    return clips


def _clips_of_staying(clips: dict[str, list], deletes: Collection[str]) -> set[str]:
    """The clips in ``deletes`` that are beside a photo that stays."""
    return {
        clip.source_path
        for photo, own in clips.items() if photo not in deletes
        for clip in own if clip.source_path in deletes
    }


def _path_without_suffix(row: object) -> str:
    return os.path.splitext(row.source_path)[0].casefold()


def _has_the_clips(row: object, keeper: object, clips: dict[str, list], deletes: Collection[str]) -> bool:
    """True when every clip of ``row`` is also beside ``keeper``, and stays there."""
    return all(
        any(
            _same_picture(clip, own)
            for own in clips.get(keeper.source_path, ()) if own.source_path not in deletes
        )
        for clip in clips.get(row.source_path, ())
    )


# What the scan said about a file as a copy of another one.
_VERDICT = ("action", "reason", "match_confidence", "hamming_distance", "duplicate_of", "other_shot")


def _take_over(best: object, first: object) -> None:
    """When ``best`` was a copy and ``first`` an original, exchange what the scan said about
    them: they show one picture, and now ``first`` is the copy. An original without a date
    stays one, as it goes only for the same bytes (:func:`_dated_or_same_bytes`)."""
    if best.action != "EXACT" or first.action in _DUPLICATE_ACTIONS or not first.shot_date:
        return
    for name in _VERDICT:
        one, other = getattr(best, name), getattr(first, name)
        setattr(best, name, other)
        setattr(first, name, one)
    first.reason = f"the same picture as {os.path.basename(best.source_path)}, which holds more"


def _score_in_order(order: list) -> None:
    """Raise scores by next to nothing until they rank the files as ``order`` does."""
    for row, after in reversed(list(pairwise(order))):
        if (-row.score, row.source_path) > (-after.score, after.source_path):
            row.score = math.nextafter(after.score, math.inf)


def _dated_or_same_bytes(row: object, keeper: object) -> bool:
    """An original without a known date goes only for a byte copy."""
    return bool(getattr(row, "shot_date", None)) or row.source_hash == keeper.source_hash


def _without_a_twin(
    rows: list, deletes: set[str], clips: dict[str, list] | None = None, is_same: Callable = _same_picture
) -> set[str]:
    """Paths in ``deletes`` that no file staying in their group equals. With ``clips`` a
    photo needs its clips beside that file too.

    Taking them out only adds files that stay, so what is left keeps its twin."""
    staying: dict[str, list] = defaultdict(list)
    for row in rows:
        if row.group_id is not None and row.source_path not in deletes:
            staying[row.group_id].append(row)
    return {
        row.source_path
        for row in rows
        if row.source_path in deletes
        and not any(
            is_same(row, kept) and _has_the_clips(row, kept, clips or {}, deletes)
            for kept in staying[row.group_id]
        )
    }


def _one_of_each_picture(rows: list, unproven: set[str], clips: dict[str, list], is_same: Callable) -> set[str]:
    """Paths in ``unproven`` without those that equal another one of them.

    None equals a file that stays, so all would stay, also two with the same bytes.
    The better one is enough; it proves the other."""
    staying: dict[str, list] = defaultdict(list)
    for row in sorted(
        (row for row in rows if row.source_path in unproven),
        key=lambda row: (not row.shot_date, -row.score, row.source_path),
    ):
        if not any(
            is_same(row, kept) and _has_the_clips(row, kept, clips, ())
            for kept in staying[row.group_id]
        ):
            staying[row.group_id].append(row)
    return {row.source_path for group in staying.values() for row in group}


def doubt_unproven_copies(
    rows: list, *, confirm_below: str, rules: RuleToggles = LEGACY_RULES
) -> set[str]:
    """Lower the confidence of every ``EXACT`` row that would be marked for delete
    although no file that stays is the same picture, and of a kept one that is not
    the same picture as its original. Return their paths.

    ``EXACT`` rests on reduced grey pictures and mean colours. Two colourings of
    one old photo pass that, and so does a file saved again at a lower quality:
    the kept one may be the worse. A Live Photo whose clip is not also beside the file
    that stays is not proven either, same bytes or not: the clip would be lost, or left
    without its photo. At ``"low"`` a row is never marked and its group
    is one that needs a look. When the user lets similar photos be marked (B8 off at
    "medium"), only the clips are asked about: an unproven copy is at least a similar photo.
    A clip that would go while a photo beside it stays is doubted always."""
    similar_may_go = not rules.b8 and confirm_below == "medium"
    is_same = (lambda row, kept: True) if similar_may_go else _same_picture
    keepers = top_score_path_per_group(rows)
    # "Keep best" offers exact copies also when the scan may mark none (B3 off).
    rules = replace(rules, b3=True)
    base, _ = _aggressive_sets(rows, keepers, confirm_below=confirm_below, rules=rules)
    clips = _clips_beside(rows)
    left = _clips_of_staying(clips, base)
    going = base - left
    unproven = _one_of_each_picture(rows, _without_a_twin(rows, going, clips, is_same), clips, is_same)
    unproven |= left | _clips_of_staying(clips, going - unproven)
    originals = {} if similar_may_go else {
        row.source_path: row for row in rows if row.source_path not in base
    }
    for row in rows:
        original = originals.get(getattr(row, "duplicate_of", None))
        if row.source_path in keepers and original and not (
            _same_picture(original, row) and _has_the_clips(original, row, clips, base)
        ):
            unproven.add(row.source_path)
    doubted = [r for r in rows if r.source_path in unproven and r.action in _DUPLICATE_ACTIONS]
    for row in doubted:
        row.match_confidence = "low"
    return {row.source_path for row in doubted}


def call_other_shots_similar(rows: list, deletes: Collection[str]) -> int:
    """GROUPING 23: turn every ``EXACT`` row that is another shot than its original
    (``other_shot``) into a ``REVIEW_DUPLICATE``. Return how many.

    Runs last and leaves ``match_confidence`` alone, so no mark can change; "Keep best"
    lets such a shot stay. A row that is marked because a file that stays is the same
    picture remains ``EXACT``: it is a copy of that one."""
    marked = set(deletes)
    copies = marked - _without_a_twin(rows, marked)
    changed = [
        row for row in rows
        if row.other_shot and row.action == "EXACT" and row.source_path not in copies
    ]
    for row in changed:
        row.action = "REVIEW_DUPLICATE"
    return len(changed)


def identical_to_keeper(
    rows: list, keepers: set[str], *, confirm_below: str
) -> set[str]:
    """Paths of the rows the scan called an original although the file that stays
    is the same picture.

    The scan names one file of a picture the original and the others its copies;
    the score may then keep a copy. The original carries no duplicate action, so
    the chain could never mark it and the group stayed open with two equal files.

    ``keepers`` includes the keeper of every picture in a burst. A group that
    needs a look is left out: its original is the file the review compares
    against. So is a Live video beside its photo, which only B6 may decide, and a photo
    whose clip is not also beside the file that stays."""
    originals = [
        row
        for row in rows
        if row.source_path not in keepers and getattr(row, "action", "") not in _DUPLICATE_ACTIONS
    ]
    if not originals:  # most groups: every file that may go is a copy already
        return set()
    needs_look = groups_needing_look(rows, confirm_below)
    live_videos = live_photo_stills(rows)
    clips = _clips_beside(rows)
    kept_by_group: dict[str, list] = defaultdict(list)
    for row in rows:
        if row.group_id is not None and row.source_path in keepers:
            kept_by_group[row.group_id].append(row)
    return {
        row.source_path
        for row in originals
        if row.source_path not in live_videos
        and row.group_id not in needs_look
        and any(
            _same_picture(row, kept)
            and _dated_or_same_bytes(row, kept)
            and _has_the_clips(row, kept, clips, ())
            for kept in kept_by_group.get(row.group_id, ())
        )
    }


def _area(row: object) -> int:
    return (getattr(row, "pixel_width", None) or 0) * (getattr(row, "pixel_height", None) or 0)


def reduced_copy_candidates(rows: list) -> list[tuple]:
    """Return ``(copy, kept)`` for every row that may be a reduced copy of a file
    that stays: an undated near duplicate beside a dated file with more pixels and
    more bytes. Only a look at both pictures can confirm it.

    Left out are videos, RAW files, and a photo with its own Live video, whose
    motion the kept file may lack."""
    keepers, _ = _protected_rows(rows, top_score_path_per_group(rows))
    live_photos = _clips_beside(rows)
    kept_by_group: dict[str, list] = defaultdict(list)
    for row in rows:
        if (
            row.group_id is not None
            and row.source_path in keepers
            and row.shot_date
            and not is_video(row.source_path)
            and not _is_raw_path(row.source_path)
        ):
            kept_by_group[row.group_id].append(row)
    pairs = []
    for row in rows:
        if (
            row.action != "REVIEW_DUPLICATE"
            or row.shot_date
            or row.source_path in keepers
            or row.source_path in live_photos
            or is_video(row.source_path)
            or _is_raw_path(row.source_path)
        ):
            continue
        larger = [
            kept
            for kept in kept_by_group.get(row.group_id, ())
            if _area(kept) > _area(row) > 0
            and (kept.file_size_bytes or 0) > (row.file_size_bytes or 0) > 0
            and _holds_all_of(kept, row)
        ]
        # In a burst the content group names the picture the copy belongs to. A larger
        # file of another shot proves nothing: the copy would go as the last one of its own.
        content = getattr(row, "content_group_id", None)
        if content:
            larger = [kept for kept in larger if kept.content_group_id == content]
        if larger:
            pairs.append((row, larger[0]))
    return pairs


def _is_doubted(row: object) -> bool:
    return row.action == "EXACT" and row.match_confidence == "low"


def same_pixels_candidates(rows: list, *, confirm_below: str) -> list[tuple]:
    """Return ``(copy, kept)`` for every photo that may show the very same picture as the
    best file: a doubted copy (:func:`doubt_unproven_copies` runs before this) of the same
    size in pixels, with no date, place or maker note of its own. Only a look at both
    pictures can confirm it.

    The best file may itself be the doubted one. Then the other one is the scan's
    "original", and it is asked about too. A photo that is merely similar is not. A
    photo with its own Live video is left out: the kept file may lack its motion. Nothing
    is asked when the scan may decide on files of "medium" confidence: the answer would
    let it mark files of a group that it leaves to the user without."""
    if confirm_below != "high":
        return []
    live_photos = _clips_beside(rows)
    pictures: dict[str, list] = defaultdict(list)
    for row in rows:
        if row.group_id is not None and row.score is not None:
            pictures[getattr(row, "content_group_id", None) or row.group_id].append(row)
    pairs = []
    for files in pictures.values():
        kept = min(files, key=lambda row: (-row.score, row.source_path))
        if is_video(kept.source_path) or _is_raw_path(kept.source_path):
            continue
        pairs += [
            (row, kept)
            for row in files
            if row is not kept
            and (_is_doubted(row) or (row.action not in _DUPLICATE_ACTIONS and _is_doubted(kept)))
            and row.source_path not in live_photos
            and _area(row) > 0
            and (row.pixel_width, row.pixel_height) == (kept.pixel_width, kept.pixel_height)
            and _loses_no_fact(row, kept)
        ]
    return pairs


def call_same_pixels(copy: object, kept: object) -> None:
    """Write down that ``copy`` shows the same picture as ``kept``.

    ``copy`` becomes a similar photo with that reason: the scan never marks it, and
    "Keep best" offers to delete it. When the scan had taken it for the original of
    ``kept``, the two change places, so no later order of the files can offer ``kept``
    as the copy."""
    if copy.action not in _DUPLICATE_ACTIONS:
        kept.action = "" if kept.shot_date else copy.action
        kept.reason, kept.match_confidence = "", None
    copy.action, copy.reason, copy.match_confidence = "REVIEW_DUPLICATE", SAME_PIXELS_REASON, "medium"
    copy.copy_of = kept.source_path


def copies_of_kept(rows: list, deletes: Collection[str]) -> list[Copy]:
    """Each file that is a sure copy, with the file that it is one of.

    That is every file in ``deletes`` that equals one that stays, and every file that a
    look at both pictures named (``copy_of``), which the scan only suggests."""
    staying: dict[str, list] = defaultdict(list)
    for row in rows:
        if row.group_id is not None and row.source_path not in deletes:
            staying[row.group_id].append(row)
    found = []
    for row in rows:
        if row.source_path in deletes:
            twins = [kept for kept in staying[row.group_id] if _same_picture(row, kept)]
            if twins:
                kept = min(twins, key=lambda one: _twin_order(row, one))
                same = row.source_hash and row.source_hash == kept.source_hash
                found.append(Copy(row.source_path, kept.source_path, SAME_FILE if same else SAME_PHOTO))
        elif row.copy_of and row.reason in _LOOKED_AT_REASONS:
            why = SMALLER if row.reason == SMALLER_COPY_REASON else SAME_PHOTO
            found.append(Copy(row.source_path, row.copy_of, why, is_marked=False))
    return found


def _twin_order(row: object, kept: object) -> tuple:
    """The same bytes first, then a file that is not itself suggested to go, then the best."""
    return (kept.source_hash != row.source_hash, bool(kept.copy_of), -(kept.score or 0), kept.source_path)


def _delete_blocker(
    row: object,
    keepers: set[str],
    raw_protected: set[str],
    twins: set[str],
    *,
    confirm_below: str,
    rules: RuleToggles,
) -> str | None:
    """PR-4a — the first reason a row may not be auto-deleted, or ``None``.

    The checks run in a fixed order, and the first hit wins. Under
    :data:`LEGACY_RULES` the chain is exactly the pre-PR-4a filter. The rule
    blockers ("B4", "B3", "B8") can only remove a row from the delete set.
    ``twins`` (:func:`identical_to_keeper`) are judged as EXACT rows.
    """
    if row.group_id is None or row.score is None:
        return "unranked"
    if row.source_path in keepers:
        return "keeper"
    action = "EXACT" if row.source_path in twins else getattr(row, "action", "")
    if action not in _DUPLICATE_ACTIONS:
        return "action"
    if getattr(row, "match_confidence", None) == "low":
        return "low"
    if below_threshold(row, confirm_below):
        return "threshold"
    if rules.b4 and row.source_path in raw_protected:
        return "B4"
    if not rules.b3 and action == "EXACT":
        return "B3"
    if rules.b8 and action != "EXACT":
        return "B8"
    return None


def _keep_one_motion_clip(followers: set[str], base: set[str], rows: list) -> set[str]:
    """PR-4b — drop followers until each capture keeps a non-deleted clip.

    A capture is the set of videos sharing a group and a ContentIdentifier.
    A follower stays only when another video of its capture is neither in
    ``base`` nor a follower. Dropping a follower only adds a non-deleted
    clip, so the loop ends in a state where every survivor has one beside it.
    """
    captures: dict[tuple[str, str], list[str]] = defaultdict(list)
    capture_of: dict[str, tuple[str, str]] = {}
    for row in rows:
        cid = content_identifier(row)
        if row.group_id is None or cid is None or not is_video(row.source_path):
            continue
        key = (row.group_id, cid)
        captures[key].append(row.source_path)
        capture_of[row.source_path] = key
    kept = set(followers)
    changed = True
    while changed:
        changed = False
        for video in sorted(kept):
            clips = captures[capture_of[video]]
            if not any(clip not in base and clip not in kept for clip in clips):
                kept.discard(video)
                changed = True
    return kept


def _live_video_followers(
    rows: list, base: set[str], keepers: set[str], *, rules: RuleToggles
) -> set[str]:
    """PR-4b — the Live videos that follow their photo into aggressive delete.

    A video follows when every qualifying still is in ``base``. It must not be
    in ``base`` already, nor be a keeper. An EXACT video is left alone when B3
    is off, the same as B3 leaves it. The motion guard then keeps one clip
    per capture (:func:`_keep_one_motion_clip`).
    """
    by_path = {row.source_path: row for row in rows}
    followers = {
        video
        for video, photos in live_photo_stills(rows).items()
        if video not in base
        and video not in keepers
        and all(photo in base for photo in photos)
        and (rules.b3 or getattr(by_path[video], "action", "") != "EXACT")
    }
    return _keep_one_motion_clip(followers, base, rows)


def _aggressive_sets(
    rows: list,
    keepers: set[str],
    *,
    confirm_below: str,
    rules: RuleToggles,
    same_clip_only: bool = False,
) -> tuple[set[str], set[str]]:
    """Return ``(base, followers)``: the chain's deletes and the B6 followers.

    ``base`` is the rule chain of :func:`_delete_blocker` alone. ``followers``
    is empty unless ``rules.b6`` is on, so with B6 off the delete set is v1's.
    With ``same_clip_only`` (the scan) a video follows only when the same clip stays, and
    no clip goes while a photo beside it stays.
    """
    keepers, raw_protected = _protected_rows(rows, keepers)
    twins = identical_to_keeper(rows, keepers, confirm_below=confirm_below)
    base = {
        row.source_path for row in rows
        if _delete_blocker(
            row, keepers, raw_protected, twins, confirm_below=confirm_below, rules=rules
        ) is None
    }
    followers: set[str] = set()
    if rules.b6:
        followers = _live_video_followers(rows, base, keepers, rules=rules)
    if same_clip_only:
        base -= _clips_of_staying(_clips_beside(rows), base)
        followers -= _without_a_twin(rows, base | followers)
    return base, followers


def non_keepers_for_aggressive_delete(
    rows: Iterable,
    keepers: set[str],
    *,
    confirm_below: str = "medium",
    rules: RuleToggles = LEGACY_RULES,
) -> set[str]:
    """Return source_paths to auto-mark ``user_decision='delete'`` in the
    aggressive auto-select path (#393).

    A non-keeper qualifies only when it is a ranked peer in a scored group
    (has both ``group_id`` and ``score``) and is not itself the keeper.

    #536 — the row's ``action`` must be in :data:`_DUPLICATE_ACTIONS`
    (``EXACT`` / ``REVIEW_DUPLICATE``). A Ref-tier row (``""`` / ``KEEP`` /
    ``UNDATED``) pulled into a group by the ungated pair edge renders as a
    "—" passenger and is NOT a duplicate the engine asserted — auto-deleting
    it risks removing a complementary original (the same-stem RAW+JPG /
    Live-Photo case). Only positively-classified duplicates are eligible, plus a
    row that is the very same picture as the file that stays
    (:func:`identical_to_keeper`), which loses nothing.

    #517 — rows whose ``match_confidence`` is ``"low"`` (a pHash-only
    near-duplicate match with no independent dHash agreement) are EXCLUDED,
    so a shaky match is never auto-deleted; the user confirms it manually.
    Rows lacking ``match_confidence`` (older shapes) are treated as not-low and
    remain eligible *provided* their action is a duplicate action.

    #1047 / PR-3 — a row BELOW ``confirm_below`` (see
    :func:`below_threshold`) is EXCLUDED too. At ``"high"`` a REVIEW_DUPLICATE
    row (same pHash, pixels differ) is a near-duplicate, not a copy, and must
    not be deleted as one; an EXACT copy in the same group stays eligible. At
    ``"medium"`` the set is exactly the #517 set. The default ``"medium"``
    keeps existing callers on #517 semantics.

    #824 — when a group's keeper is a RAW, the best non-RAW row is protected
    alongside it (:func:`_raw_displaced_keepers`). A RAW joining a component
    via the new exact-tier complementary edge must not demote the lossy row it
    outscored into the delete set; without this, the review-time
    "Keep best" path wrote ``decision='delete'`` onto a JPEG export
    that nothing had asked to delete before.

    GROUPING 20 — in a group that a burst joined, the best row of each picture is
    protected too (:func:`_protected_rows`).

    PR-4a — ``rules`` (see :mod:`core.services.auto_select_rules`) narrows
    this set. B4 off drops the #824 protection above. B3 off spares every
    EXACT row. B8 on keeps only EXACT rows, at either threshold. The default
    :data:`LEGACY_RULES` gives the pre-PR-4a set, so existing callers are
    unchanged. The chain lives in :func:`_delete_blocker`.

    PR-4b — B6 is the one rule that adds to this set. With ``rules.b6`` on, a
    Live video whose qualifying stills are all in the chain's set joins it
    (:func:`_live_video_followers`). B6 off returns the chain's set alone.

    Args:
        rows: Iterable of ``ManifestRow``-shaped objects (``group_id``,
            ``source_path``, ``score``, ``action``, ``match_confidence``).
        keepers: The per-group keepers from :func:`top_score_path_per_group`.
        confirm_below: ``"high"`` or ``"medium"``; the threshold.
        rules: The rule toggles; defaults to the legacy behaviour.

    Returns:
        Set of ``source_path`` strings eligible for aggressive auto-delete.
    """
    rows = list(rows)
    base, followers = _aggressive_sets(
        rows, keepers, confirm_below=confirm_below, rules=rules
    )
    return base | followers


def _is_copy(record: object) -> bool:
    """What "Keep best" may offer to delete: see :func:`best_copy_plan`."""
    action = getattr(record, "action", "")
    return action == "EXACT" or (
        action == "REVIEW_DUPLICATE" and getattr(record, "reason", "") in _LOOKED_AT_REASONS
    )


def best_copy_plan(records: Iterable) -> tuple[set[str], set[str]]:
    """Return ``(keepers, deletes)``: what "Keep best" does to ONE group.

    The review carries this plan on the rows (``suggestion``), and "Keep best" saves
    it from there, so the two can never differ. Every other row is left alone. Without
    a scored row there is nothing to keep and both sets are empty.

    Only a copy goes: an ``EXACT`` row, or one that was compared with the kept file in
    full detail (:data:`SMALLER_COPY_REASON`, :data:`SAME_PIXELS_REASON`). A photo that
    is merely similar stays. Of
    284 such photos without a date that this once offered to delete, 193 showed something
    else than the kept one, and so did 86 of 89 taken in the same second.

    The rule toggles are engine rules and do not apply here (decision 3 in
    docs/audits/auto-select-prd-2026-11/pr4-design.md).

    Args:
        records: The group's ``PhotoRecord``-shaped objects. They carry the data of
            a manifest row under other names, so they are adapted here. All are of
            one group, hence the constant ``group_id``.
    """
    records = list(records)
    plan = _plain_best_copy_plan(records)
    return _full_best_copy_plan(records) if plan is None else plan


def _plain_best_copy_plan(records: list) -> tuple[set[str], set[str]] | None:
    """The plan of a group no special rule applies to, None for any other group.

    The review asks for the plan of every group it shows, and most are like this.
    Only a burst and a RAW keeper protect further rows (:func:`_protected_rows`), and
    a row that is no copy goes only by its file hash, which the plan does not use.
    ``test_the_short_way_gives_the_same_plan`` compares it with the full way.
    """
    if any(getattr(rec, "content_group_id", None) is not None for rec in records):
        return None
    scored = [rec for rec in records if rec.score is not None]
    if not scored:
        return set(), set()
    keeper = min(scored, key=lambda rec: (-rec.score, rec.file_path)).file_path
    if _is_raw_path(keeper):
        return None
    return {keeper}, {
        rec.file_path
        for rec in scored
        if rec.file_path != keeper
        and _is_copy(rec)
        and getattr(rec, "match_confidence", None) != "low"
    }


def _full_best_copy_plan(records: list) -> tuple[set[str], set[str]]:
    """The plan through the rules that the scan uses too."""
    rows = [
        SimpleNamespace(
            group_id="g",
            source_path=rec.file_path,
            score=rec.score,
            action=rec.action if _is_copy(rec) else "",
            match_confidence=getattr(rec, "match_confidence", None),
            content_group_id=getattr(rec, "content_group_id", None),
        )
        for rec in records
    ]
    keepers = top_score_path_per_group(rows)
    if not keepers:
        return set(), set()
    return keepers, non_keepers_for_aggressive_delete(
        rows, keepers, confirm_below="medium", rules=LEGACY_RULES
    )


def plan_auto_select(
    rows: Iterable,
    *,
    aggressive: bool,
    confirm_below: str,
    rules: RuleToggles = LEGACY_RULES,
    doubted: Collection[str] = (),
) -> tuple[set[str], set[str]]:
    """Return ``(stamped, deletes)`` for the post-scan auto-select pass.

    PR-3 — a group is decided only when every one of its rows is at or above
    ``confirm_below``. Such a group gets its top scorer stamped KEEP. A group
    with a below-threshold row gets no stamp; it is shown under "Needs your
    look" instead.

    A row in ``doubted`` looks the same as the kept file but is not proven to be:
    it does not hold back the stamp. The user still decides about it, and the
    stamp shows which of the two is the better file. A doubted keeper gets none: the
    stamp would replace its level, and with it the group's "Needs your look".

    Delete protection uses every group's top scorer, stamped or not, so the
    unstamped keeper of an uncertain group is never a delete candidate. In
    aggressive mode, deletes are the eligible rows of :func:`non_keepers_for_
    aggressive_delete` (the threshold excludes below rows), less a Live video
    whose clip would be lost. The scan calls :func:`doubt_unproven_copies` first.
    No mode sets a lock. Pure: no I/O.

    Args:
        rows: ``ManifestRow``-shaped objects.
        aggressive: Whether the aggressive delete set is wanted.
        confirm_below: ``"high"`` or ``"medium"``; the threshold.
        doubted: What :func:`doubt_unproven_copies` returned.

    Returns:
        ``(stamped, deletes)`` — ``stamped`` are the keeper paths to stamp
        KEEP; ``deletes`` are paths to mark for delete (empty when not
        aggressive).
    """
    rows = list(rows)
    keepers = top_score_path_per_group(rows)
    needs_look = groups_needing_look(
        (row for row in rows if row.source_path not in doubted), confirm_below
    )
    stamped = {
        row.source_path
        for row in rows
        if row.source_path in keepers
        and row.group_id not in needs_look
        and row.source_path not in doubted
    }
    deletes: set[str] = set()
    if aggressive:
        base, followers = _aggressive_sets(
            rows, keepers, confirm_below=confirm_below, rules=rules, same_clip_only=True
        )
        deletes = base | followers
    return stamped, deletes


def rule_trace(
    rows: Iterable,
    stamped: set[str],
    *,
    aggressive: bool,
    confirm_below: str,
    rules: RuleToggles,
) -> dict[str, str]:
    """PR-4a — map each decided path to the rule that decided it.

    Values: ``"B1:keep"`` for a stamped keeper; and, only when ``aggressive``,
    ``"B3:delete"`` / ``"B1:delete"`` for a delete (EXACT or identical to the
    keeper vs. the rest) or
    ``"B3:spared"`` / ``"B4:spared"`` / ``"B8:spared"`` when a rule blocked a
    row that would otherwise be deleted, and ``"B6:delete"`` for a Live video
    that follows its photo (PR-4b; it overrides a blocker entry, since B6
    decided it). Rows held back by the threshold or the keeper pick have no
    entry, because no toggle is responsible for them.
    Pure: the trace is for the scan log and the decision log (PR-5).
    """
    rows = list(rows)
    keepers = top_score_path_per_group(rows)
    trace = {path: "B1:keep" for path in stamped}
    if not aggressive:
        return trace
    protected, raw_protected = _protected_rows(rows, keepers)
    twins = identical_to_keeper(rows, protected, confirm_below=confirm_below)
    for row in rows:
        blocker = _delete_blocker(
            row, protected, raw_protected, twins, confirm_below=confirm_below, rules=rules
        )
        if blocker is None:
            trace[row.source_path] = (
                "B3:delete"
                if row.action == "EXACT" or row.source_path in twins
                else "B1:delete"
            )
        elif blocker in ("B3", "B4", "B8"):
            trace[row.source_path] = f"{blocker}:spared"
    _, followers = _aggressive_sets(
        rows, keepers, confirm_below=confirm_below, rules=rules, same_clip_only=True
    )
    for path in followers:
        trace[path] = "B6:delete"
    return trace
