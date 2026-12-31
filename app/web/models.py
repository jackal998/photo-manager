"""HTTP boundary models and in-process task state for the web scan API."""

from __future__ import annotations

import asyncio
import os
import threading
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool

from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import (
    NEAR_DUP_THRESHOLD_MAX,
    NEAR_DUP_THRESHOLD_MIN,
    ScanConfig,
)
from core.app_service.scan_runner import hash_pool_fingerprint
from core.services.auto_select import DEFAULT_CONFIRM_BELOW, resolve_confirm_below
from core.services.burst_grouping import DEFAULT_BURST_GROUPING, resolve_burst_grouping
from core.services.auto_select_rules import DEFAULT_RULES, RuleToggles, resolve_rule_toggles


# ---------------------------------------------------------------------------
# Phase 2B — review / decision / lock / settings / fs-browse models
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Phase 2C1 — file-mutating execute routes models
# ---------------------------------------------------------------------------


class ExecuteQuestionRequest(BaseModel):
    """Body for POST /api/execute/question."""

    manifest_path: str
    scope_paths: list[str] | None = None


class ExecuteRequest(BaseModel):
    """Body for POST /api/execute."""

    manifest_path: str
    scope_paths: list[str] | None = None
    # The drives without a recycle bin that the user ticked. On any other drive a file goes
    # only into a bin, or stays.
    for_good: list[str] = []
    # A8: the locked rows the user confirmed by name (no boolean force). A
    # locked row in scope that is not named answers 409 locked_paths.
    confirmed_locked: list[str] = []
    # What the window shows, see core.app_service.review_view.list_state. When the
    # manifest holds another list, nothing is deleted: 409 list_changed.
    shown_state: int | None = None


class RemoveRequest(BaseModel):
    """Body for POST /api/remove.

    ``unmark`` names files that stay in the review and lose their delete mark: the
    clips of the photos that are skipped (R-REVIEW-7).
    """

    manifest_path: str
    file_paths: list[str]
    confirmed_locked: list[str] = []
    unmark: list[str] = []


class RestoreRequest(BaseModel):
    """Body for POST /api/restore (#909 — the Undo of an immediate Skip).

    ``relock`` names the restored rows that come back locked, because the skip
    cleared a lock they had (#1007). ``unmark`` names those that come back without
    their delete mark: a clip whose photo stays by now (R-REVIEW-7). A clip that is still
    in the review can be named too, and loses its mark. ``mark`` names the
    clips that the skip had freed and that get their delete mark back; one that is
    still in the review need not be in ``file_paths``.
    """

    manifest_path: str
    file_paths: list[str]
    confirmed_locked: list[str] = []
    relock: list[str] = []
    unmark: list[str] = []
    mark: list[str] = []


class PruneRequest(BaseModel):
    """Body for POST /api/prune."""

    manifest_path: str
    include_actioned: bool = False
    # Explicit-list prune (#686): when provided, prune EXACTLY these paths
    # (intersected with the current singletons, under-roots, unlocked) instead
    # of pruning by category. This mirrors the Qt desktop's
    # ``_apply_singleton_prune(to_prune)`` where the caller (the prune dialog /
    # lock-gate verdict) computes the precise set — e.g. "prune only this
    # Unlock&Applied locked singleton, keep the plain bucket". ``None`` keeps the
    # original category behaviour (all plain + optionally all actioned).
    paths: list[str] | None = None
    # #983: a locked singleton in scope is refused (409 locked_paths) unless the
    # client names it in confirmed_locked (A8, no boolean force). Each named
    # row is pruned and unlocked in the same write.
    confirmed_locked: list[str] = []


class SaveRequest(BaseModel):
    """Body for POST /api/save."""

    manifest_path: str
    target_path: str | None = None


class RevealRequest(BaseModel):
    """Body for POST /api/reveal."""

    file_path: str


class ExecuteResult(BaseModel):
    """Response for POST /api/execute."""

    success_paths: list[str]
    failed: list[list[str]]   # list of [path, reason] pairs
    ignored: list[str]
    missing: list[str]
    log_path: str | None = None
    # None: the list could not be read again.
    groups: list[Any] | None
    # Paths where the file was deleted from disk but the DB outcome write
    # failed.  The deletion succeeded (file is gone); the manifest row was
    # not updated.  These paths also appear in success_paths.
    db_write_failed: list[str] = []
    # Of success_paths too: gone, although the delete reported an error.
    gone_with_error: list[str] = []
    # The one of them that was to go to the Recycle Bin, and is gone for good.
    past_bin: str | None = None
    # The deletes ended early because of an error.
    stopped: bool = False


class RemoveResult(BaseModel):
    """Response for POST /api/remove."""

    removed: int
    # None: the list could not be read again.
    groups: list[Any] | None


class RestoreResult(BaseModel):
    """Response for POST /api/restore."""

    restored: int
    groups: list[Any] | None


class PruneResult(BaseModel):
    """Response for POST /api/prune."""

    pruned: list[str]
    locked_skipped: list[str]
    groups: list[Any] | None


class PruneCandidatesRequest(BaseModel):
    """Body for POST /api/prune/candidates."""

    manifest_path: str


class PruneCandidatesResult(BaseModel):
    """Response for POST /api/prune/candidates (#686).

    The current singletons classified into the three buckets the prune flow
    branches on. The web review view drops single-member groups, so the
    frontend asks the backend (which has the SQL) what singletons exist.
    """

    plain: list[str]
    actioned: list[str]
    locked: list[str]


class SaveResult(BaseModel):
    """Response for POST /api/save."""

    saved_to: str
    updated: int


class RevealResult(BaseModel):
    """Response for POST /api/reveal."""

    status: str


class DecisionItem(BaseModel):
    """One file-path → decision mapping in a batch decision update.

    ``locked`` (A7, design 3.3) sets the row's lock in the same statement as
    its decision: None keeps today's behaviour, True locks the row, False
    unlocks it. A locked row in the write set still needs its path named in
    ``confirmed_locked``, whatever its ``locked`` value; an unlocked row needs
    no name to be locked. Undo sends it on every row it restores.
    """

    file_path: str
    decision: str
    locked: bool | None = None


class HandledUpdate(BaseModel):
    """Whether the user has decided the groups of these files, for these files alone."""

    file_paths: list[str]
    value: bool


class DecisionUpdate(BaseModel):
    """Body for PATCH /api/decision.

    ``confirmed_locked`` names the locked rows the user saw in the lock dialog
    (A6, design 3.1). No boolean force exists here: a request that still sends
    ``force_locked`` has the field ignored and is refused like an unforced one.

    ``handled`` is written together with the decisions, which may then be empty.
    """

    manifest_path: str
    decisions: list[DecisionItem]
    confirmed_locked: list[str] = []
    skip_locked: bool = False
    handled: HandledUpdate | None = None


class LockItem(BaseModel):
    """One file-path → locked-bool mapping in a batch lock update."""

    file_path: str
    locked: bool


class LockUpdate(BaseModel):
    """Body for PATCH /api/lock."""

    manifest_path: str
    locks: list[LockItem]


class SettingsUpdate(BaseModel):
    """Body for PATCH /api/settings — dotted keys and their new values."""

    updates: dict[str, Any]


class BulkDecideRequest(BaseModel):
    """Body for POST /api/action/bulk-decide."""

    manifest_path: str
    field: str
    pattern: str
    action: str
    confirmed_locked: list[str] = []
    skip_locked: bool = False
    preview: bool = False
    # What the window shows, see core.app_service.review_view.list_state.
    shown_state: int | None = None
    # The way of grouping the window shows. Another one in the list: 409 list_changed.
    grouping: str | None = None


class GroupFileState(BaseModel):
    """One file's decision and lock."""

    file_path: str
    decision: str
    locked: bool


class BulkDecideResult(BaseModel):
    """Response for POST /api/action/bulk-decide."""

    matched: int
    affected_paths: list[str]
    action_applied: str
    # Clips that lost their delete mark, because the action keeps or skips their photo.
    freed_clips: list[str] = []
    # The whole list, which replaces the one shown; empty when ``changed`` is given.
    groups: list[Any]
    # The files the action changed; the rest of the list is as the window shows it.
    changed: list[GroupFileState] | None = None


class GroupingUpdate(BaseModel):
    """Body for POST /api/grouping: read the list in this way of grouping from now on."""

    manifest_path: str
    grouping: str


class DecideGroupRequest(BaseModel):
    """Body for POST /api/action/decide-group: the decision for one whole group."""

    manifest_path: str
    # Every file the window shows in the group.
    file_paths: list[str] = Field(min_length=2)
    delete_paths: list[str] = []
    lock_paths: list[str] = []
    confirmed_locked: list[str] = []


class DecideGroupResult(BaseModel):
    """Response for POST /api/action/decide-group: the group's files before and after,
    in the order of the request."""

    before: list[GroupFileState]
    after: list[GroupFileState]
    handled_before: bool
    # What an Undo opens again: the files that were not handled before.
    opened_by_undo: list[str]


class GroupChoiceModel(BaseModel):
    """What the user wants for one group, as in DecideGroupRequest."""

    file_paths: list[str] = Field(min_length=2)
    delete_paths: list[str] = []
    lock_paths: list[str] = []


class DecideGroupsRequest(BaseModel):
    """Body for POST /api/action/decide-groups: a page of groups, or all that are left. All
    or nothing."""

    manifest_path: str
    groups: list[GroupChoiceModel] = Field(min_length=1)
    # Every file stays as the list file has it: the window may show an older mark.
    as_marked: bool = False


class DecideGroupsResult(BaseModel):
    """Response for POST /api/action/decide-groups, in the order of the request."""

    groups: list[DecideGroupResult]


class WebScanRequest(BaseModel):
    """HTTP boundary model for POST /api/scan.

    All path values are plain strings here; ``.to_config()`` wraps them
    in Path objects and builds the ScanConfig dataclass.  The dataclass
    __post_init__ clamps exif_workers — no re-clamping needed here.
    """

    # Required: at least one source label → directory path.
    sources: dict[str, str]
    output_path: str

    # Optional pipeline tuning fields — defaults mirror ScanConfig.
    recursive_map: dict[str, bool] = {}
    source_priority: dict[str, int] | None = None
    # #876 — the near-duplicate thresholds are bounded HERE, not only in the
    # two dialogs. ``classify`` groups on ``0 < distance <= threshold`` and
    # photographic pHash distances are always even, so a ``1`` returns "no
    # near-duplicates found" with no error — the same lying outcome #823
    # removed from the UI. The API is the trust boundary, so a scripted or
    # hand-rolled client gets a 422 naming the floor instead of a silent
    # empty tier. Bounds come from the shared constants so the wire contract
    # and both dialogs cannot drift apart.
    threshold: int = Field(
        default=10, ge=NEAR_DUP_THRESHOLD_MIN, le=NEAR_DUP_THRESHOLD_MAX
    )
    # The mean-colour gate is a different predicate (an L2 distance, where 0
    # legitimately means "off") and keeps its own unbounded 0-100 usage.
    mean_color_threshold: int = 30
    dhash_threshold: int = Field(
        default=10, ge=NEAR_DUP_THRESHOLD_MIN, le=NEAR_DUP_THRESHOLD_MAX
    )
    limit: int | None = None
    workers: int = 4
    # None = "server resolves from settings.json" (see resolved_with()); an
    # explicit value in the request is always honored untouched. This mirrors
    # the Qt ScanDialog default of "auto" hash-pool + settings-read exif
    # workers, rather than hardcoding a value at the HTTP boundary (#652).
    exif_workers: int | None = None
    hash_pool: str | None = None
    hash_pool_rates: dict | None = None
    auto_select_enabled: bool = False
    auto_select_aggressive_delete: bool = False
    # None = resolve from settings.json (scan.auto_select.confirm_below).
    auto_select_confirm_below: Literal["high", "medium"] | None = None
    # PR-4a. None = resolve from settings.json (scan.auto_select.rules); a
    # partial object is merged over the defaults. Unknown ids and non-bool
    # values are refused with 422 by the Literal keys and StrictBool values.
    # B8 is no rule any more: a page from before still sends it, and nothing reads it.
    auto_select_rules: dict[Literal["B3", "B4", "B5", "B6", "B7", "B8"], StrictBool] | None = None
    # GROUPING 20. None = resolve from settings.json (scan.burst_grouping).
    burst_grouping: Literal["camera_run", "content"] | None = None
    autotune_read_knee: bool = False
    autotune_knees: dict = {}
    # Also the files that have not changed since an earlier scan read them.
    read_every_file: bool = False
    # The language the page shows. The settings do not know it while nobody has chosen one.
    locale: str = "en"

    def resolved_with(self, settings) -> "WebScanRequest":
        """Return a NEW WebScanRequest with calibration fields read back from settings.

        Mirrors the Qt desktop's per-scan resolution (scan_dialog.py
        ``_resolve_hash_pool`` + the ``scan.exif_workers`` /
        ``scan.read_knee_cache`` reads in ``_start_scan``): the web scan path
        previously hardcoded ``hash_pool="thread"``, ``exif_workers=2``, and
        never read the hash-pool / read-knee calibration caches, so every web
        scan re-measured from scratch instead of reusing a prior scan's
        calibration (#652).

        Only fields left at their unset default (``None`` / empty dict) are
        resolved from ``settings``; any value explicitly supplied by the
        caller is returned unchanged. ``settings`` is any object exposing
        ``get`` (e.g. ``JsonSettings``).
        """
        hash_pool = self.hash_pool if self.hash_pool is not None else settings.get("scan.hash_pool", "auto")

        hash_pool_rates = self.hash_pool_rates
        if hash_pool_rates is None and hash_pool == "auto":
            fp = hash_pool_fingerprint(
                {label: Path(p) for label, p in self.sources.items()},
                dict(self.recursive_map),
                os.cpu_count() or 4,
            )
            cache = settings.get("scan.hash_pool_cache", {}) or {}
            hash_pool_rates = cache.get(fp)

        autotune_knees = self.autotune_knees or (settings.get("scan.read_knee_cache", {}) or {})

        exif_workers = self.exif_workers
        if exif_workers is None:
            exif_workers = settings.get("scan.exif_workers", 2)
            try:
                exif_workers = int(exif_workers)
            except (TypeError, ValueError):
                exif_workers = 2

        confirm_below = self.auto_select_confirm_below
        if confirm_below is None:
            confirm_below = resolve_confirm_below(
                settings.get("scan.auto_select.confirm_below")
            )

        burst_grouping = self.burst_grouping
        if burst_grouping is None:
            burst_grouping = resolve_burst_grouping(settings.get("scan.burst_grouping"))

        if self.auto_select_rules is None:
            rules = resolve_rule_toggles(settings.get("scan.auto_select.rules")).to_dict()
        else:
            rules = RuleToggles.from_mapping(self.auto_select_rules, DEFAULT_RULES).to_dict()

        return self.model_copy(
            update={
                "hash_pool": hash_pool,
                "hash_pool_rates": hash_pool_rates,
                "autotune_knees": autotune_knees,
                "exif_workers": exif_workers,
                "auto_select_confirm_below": confirm_below,
                "auto_select_rules": rules,
                "burst_grouping": burst_grouping,
            }
        )

    def to_config(self) -> ScanConfig:
        """Build a ScanConfig from this HTTP request.

        Path()-wraps sources values and output_path; lets ScanConfig
        __post_init__ clamp exif_workers. ``hash_pool``/``exif_workers``
        fall back to their Qt-parity defaults ("auto" / 2) when the request
        was never passed through ``resolved_with()`` (e.g. direct callers,
        unit tests constructing a WebScanRequest by hand).
        """
        return ScanConfig(
            sources={label: Path(p) for label, p in self.sources.items()},
            output_path=Path(self.output_path),
            recursive_map=dict(self.recursive_map),
            source_priority=dict(self.source_priority) if self.source_priority else None,
            threshold=self.threshold,
            mean_color_threshold=self.mean_color_threshold,
            dhash_threshold=self.dhash_threshold,
            limit=self.limit,
            workers=self.workers,
            exif_workers=self.exif_workers if self.exif_workers is not None else 2,
            hash_pool=self.hash_pool if self.hash_pool is not None else "auto",
            hash_pool_rates=dict(self.hash_pool_rates) if self.hash_pool_rates else None,
            auto_select_enabled=self.auto_select_enabled,
            auto_select_aggressive_delete=self.auto_select_aggressive_delete,
            auto_select_confirm_below=(
                self.auto_select_confirm_below or DEFAULT_CONFIRM_BELOW
            ),
            auto_select_rules=RuleToggles.from_mapping(
                self.auto_select_rules or {}, DEFAULT_RULES
            ),
            burst_grouping=self.burst_grouping or DEFAULT_BURST_GROUPING,
            autotune_read_knee=self.autotune_read_knee,
            autotune_knees=dict(self.autotune_knees),
            read_every_file=self.read_every_file,
            locale=self.locale,
        )


@dataclass
class ScanTask:
    """In-process state for one scan run.

    Two SEPARATE locks guard two SEPARATE mutable structures:
    - ``buffer_lock`` guards ``event_buffer`` + ``last_event_id``
    - ``subscriber_lock`` guards ``subscriber_queues``

    The deque is only ever iterated as ``list(event_buffer)`` while
    holding buffer_lock — never iterated live.

    NOTE: ``cancel_token`` is a _CancelToken (cooperative cancel via
    .request()/.is_set()), not a bare threading.Event.  The scan thread
    is a threading.Thread (not a Process) because SseScanBus holds an
    asyncio.Queue + loop and is not picklable.  Phase 2+ may migrate to
    a subprocess via a serialisable bus transport.
    """

    task_id: str
    status: str  # 'running' | 'finished' | 'failed' | 'cancelled'
    cancel_token: _CancelToken
    event_buffer: deque = field(default_factory=lambda: deque(maxlen=500))
    last_event_id: int = 0
    terminal_event: dict[str, Any] | None = None
    # Set by SseScanBus._set_terminal() the moment the task becomes terminal;
    # used by the registry reaper to enforce the TTL (float('inf') = not yet set).
    _terminal_at: float | None = field(default=None)
    buffer_lock: threading.Lock = field(default_factory=threading.Lock)
    subscriber_lock: threading.Lock = field(default_factory=threading.Lock)
    subscriber_queues: list[asyncio.Queue] = field(default_factory=list)
    loop: asyncio.AbstractEventLoop | None = None
    thread: threading.Thread | None = None
