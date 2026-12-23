"""The burst grouping mode, a scan setting (``scan.burst_grouping``).

``"camera_run"`` (the default): shots of one camera with gaps of at most 2 s are
one group, even when the pictures differ. ``"content"``: only what the pictures
show groups them. Read at the next scan. The rule itself is
``scanner/dedup.py::_burst_edges``.
"""

from __future__ import annotations

BURST_GROUPING_CHOICES: tuple[str, ...] = ("camera_run", "content")
DEFAULT_BURST_GROUPING = "camera_run"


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
