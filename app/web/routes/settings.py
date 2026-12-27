"""GET /api/settings, PATCH /api/settings."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, HTTPException

from app.web.models import SettingsUpdate
from core.services.auto_select import DEFAULT_CONFIRM_BELOW
from core.services.auto_select_rules import DEFAULT_RULES, validate_rule_toggles
from core.services.burst_grouping import DEFAULT_BURST_GROUPING, validate_burst_grouping
from infrastructure.settings import load_settings

router = APIRouter()

# Curated set of settings keys the web UI may read/write. Keeping this
# explicit (a) prevents GET from leaking any future sensitive key in
# settings.json, and (b) bounds PATCH to known, dict-intermediate paths
# so a stray key can't silently restructure the file. Extend as the web
# UI grows to read/write more settings.
_WEB_SETTINGS_KEYS: tuple[str, ...] = (
    "sorting.defaults",
    "ui.locale",
    "ui.prune_singletons",
    "ui.scan_dialog.autotune_read_knee",
    # ScanDialog source persistence (#678-E / s23a/s23b). The list value is
    # [{"path": str, "recursive": bool}, ...] and output is a str — the same
    # shape the Qt ScanDialog._save_to_settings writes. These only pre-fill the
    # web ScanDialog on open; the scanner's sources + allowed_roots come from
    # the scan POST body, so persisting them here widens no execution boundary.
    # GET echoes these user filesystem paths back to the caller — acceptable on
    # the loopback-only (127.0.0.1) server; a future expose-beyond-loopback
    # change must reconsider this path disclosure.
    "sources.list",
    "sources.output",
    # #652 — read-back for the web scan calibration parity fix; lets the
    # web ScanDialog pre-fill/display the exif worker count the way the
    # POST /api/scan resolver (WebScanRequest.resolved_with) reads it.
    "scan.exif_workers",
    # PR-3 — the auto-select confirm threshold ("high" | "medium"). Read by the
    # scan request resolver and by GET /api/manifest; the ScanDialog select
    # writes it. Unknown values resolve to "high" server-side.
    "scan.auto_select.confirm_below",
    # PR-4a — the auto-select rule toggles, one object {"B3": bool, ...}. Read by
    # the scan request resolver and written by the ScanDialog Rules block. A
    # partial object is stored and resolved per id; see _WEB_SETTINGS_VALIDATORS.
    "scan.auto_select.rules",
    # GROUPING 20: "camera_run" | "content". Read by the scan request resolver.
    "scan.burst_grouping",
    # Cloud-analysis opt-in (privacy policy, 2026-11-06). Boolean, default
    # false. Setting only: NOTHING reads this flag yet — no cloud call exists.
    # Any future cloud tier must check it and send media only when true. Only
    # keys in _WEB_SETTINGS_VALIDATORS are type-checked; this key is stored as
    # sent, so a non-boolean PATCH value is kept as sent. The ScanDialog only
    # honours a strict boolean on load and treats anything else as off.
    "scan.cloud_analysis_opt_in",
    # #741 sub-item B — ActionDialog "Recent" patterns. Value is a list of
    # [field-or-null, pattern] 2-element arrays (JSON serialisation of the
    # Qt select_dialog.py tuple shape), most-recent-first, capped at 10.
    # This is the SAME settings key the Qt ActionDialog persists under
    # (ui.action_dialog.recent_patterns) — sharing the key lets Recent
    # entries round-trip between the desktop and web ports when they point
    # at the same settings.json. Read on the web ActionDialog's open,
    # written after a successful non-numeric-field Apply.
    "ui.action_dialog.recent_patterns",
    # The keys panel of "Decide one by one" opens by itself once; the view sets
    # this when the user closes it. The server never reads it.
    "ui.decide_view.keys_seen",
    # The places ticked last time in the simple way, and the folders added there:
    # {"chosen": [path, ...], "added": [path, ...]}. Only the page reads it.
    "simple.places",
)

def _validate_switch(value: object) -> None:
    if not isinstance(value, bool):
        raise ValueError("expected true or false")


def _validate_places(value: object) -> None:
    if not isinstance(value, dict) or set(value) != {"chosen", "added"}:
        raise ValueError("expected chosen and added")
    if not all(isinstance(paths, list) and all(isinstance(p, str) for p in paths) for paths in value.values()):
        raise ValueError("expected lists of paths")


# Served in place of None when the key has never been written. The cloud-
# analysis opt-in defaults OFF; the confirm threshold defaults to "high".
_WEB_SETTINGS_DEFAULTS: dict[str, object] = {
    "scan.cloud_analysis_opt_in": False,
    "scan.auto_select.confirm_below": DEFAULT_CONFIRM_BELOW,
    "scan.auto_select.rules": DEFAULT_RULES.to_dict(),
    "scan.burst_grouping": DEFAULT_BURST_GROUPING,
    "ui.decide_view.keys_seen": False,
}

# Keys whose value is checked before anything is written. A ValueError from
# the validator is a 422, and the whole PATCH is refused (validate-all-then-apply).
_WEB_SETTINGS_VALIDATORS: dict[str, Callable[[object], None]] = {
    "scan.auto_select.rules": validate_rule_toggles,
    "scan.burst_grouping": validate_burst_grouping,
    "ui.decide_view.keys_seen": _validate_switch,
    "simple.places": _validate_places,
}


@router.get("/api/settings")
def get_settings() -> dict:
    """Return the allowlisted web-facing settings as a dict.

    Declared a plain ``def`` so FastAPI runs it in its worker threadpool:
    ``load_settings()`` does a real ``Path.exists()`` + ``open()`` +
    ``json.load()``, and on ``async def`` that ran on the event loop and
    stalled every other request (incl. the SSE scan stream) for the read's
    duration. See #790.

    Only keys in _WEB_SETTINGS_KEYS are returned — this prevents GET from
    leaking any future sensitive key that might be added to settings.json.

    ``sources.list`` is resolved through the shared migration helper so an
    upgrader carrying only the legacy ``sources.{iphone,takeout,jdrive}``
    keys (no ``sources.list``) still gets their source list in the web UI —
    the same reconstruction the Qt ScanDialog performs (#258).

    Returns:
        200 {<allowlisted key>: value, ...}  (absent keys return None)
    """
    from core.app_service.settings_migration import resolve_source_entries

    settings = load_settings()
    result = {key: settings.get(key) for key in _WEB_SETTINGS_KEYS}
    for key, default in _WEB_SETTINGS_DEFAULTS.items():
        if result.get(key) is None:
            result[key] = default
    if not result.get("sources.list"):
        resolved = resolve_source_entries(settings)
        if resolved:
            result["sources.list"] = resolved
    return result


@router.patch("/api/settings")
def patch_settings(body: SettingsUpdate) -> dict:
    """Apply dotted-key updates and persist.

    Plain ``def`` for the same reason as :func:`get_settings`, and more so:
    ``settings.save()`` is an atomic write that ends in ``os.fsync()``, which
    blocks until the disk acknowledges. On the event loop that froze the whole
    server. See #790.

    Only keys in _WEB_SETTINGS_KEYS are accepted. All keys in the request
    are validated before any write is applied (validate-all-then-apply) —
    the ordering is unchanged by the threadpool dispatch.

    Returns:
        200 {updated: int}
        400 if any key is not in the allowlist
        422 on write error
    """
    for key in body.updates:
        if key not in _WEB_SETTINGS_KEYS:
            raise HTTPException(
                status_code=400,
                detail=f"settings key not writable: {key!r}",
            )
    for key, value in body.updates.items():
        validator = _WEB_SETTINGS_VALIDATORS.get(key)
        if validator is None:
            continue
        try:
            validator(value)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid value for {key}: {exc}",
            ) from exc
    settings = load_settings()
    try:
        for key, value in body.updates.items():
            settings.set(key, value)
    except TypeError as exc:
        # #658: a non-dict intermediate node now raises instead of being
        # silently clobbered — surface it as a client-visible 422.
        raise HTTPException(
            status_code=422,
            detail=f"Failed to apply settings update: {exc}",
        ) from exc
    try:
        settings.save()
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Failed to save settings: {exc}",
        ) from exc
    return {"updated": len(body.updates)}
