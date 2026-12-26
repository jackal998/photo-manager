"""How new lists are grouped, a scan setting (``scan.burst_grouping``).

A scan stores every way of grouping and marks the same files whatever the setting
is; it only says in which way the new list opens (infrastructure/list_settings.py).
The key and its values are older than that: ``"camera_run"`` (the default) is
look-alikes and bursts, ``"content"`` is look-alikes. Kept, so a choice made before
goes on to count.
"""

from __future__ import annotations

from infrastructure.list_settings import LOOK_ALIKES, LOOK_ALIKES_AND_BURSTS

_WAYS = {"camera_run": LOOK_ALIKES_AND_BURSTS, "content": LOOK_ALIKES}
BURST_GROUPING_CHOICES: tuple[str, ...] = tuple(_WAYS)
DEFAULT_BURST_GROUPING = "camera_run"


def start_way(burst_grouping: str) -> str:
    """The way of grouping in which a list from a scan with this setting opens."""
    return _WAYS[burst_grouping]


def resolve_burst_grouping(value: object) -> str:
    """Return ``value`` when it is a known mode, else the default."""
    if isinstance(value, str) and value in BURST_GROUPING_CHOICES:
        return value
    return DEFAULT_BURST_GROUPING


def validate_burst_grouping(value: object) -> None:
    """Raise ``ValueError`` unless ``value`` is a known mode."""
    if not isinstance(value, str) or value not in BURST_GROUPING_CHOICES:
        raise ValueError(
            f"scan.burst_grouping must be one of {', '.join(BURST_GROUPING_CHOICES)}"
        )
