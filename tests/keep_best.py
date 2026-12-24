"""The "Keep best" button for tests, as the window presses it: the rows of the list say
what goes and what stays (``suggestion``), and the group is saved as one decision.
Mirrors ``keepBestState`` in frontend/src/lib/groupState.ts.
"""
from __future__ import annotations

from pathlib import Path

from core.app_service.group_decision import decide_group
from core.app_service.review_service import load_review


def keep_best(manifest: str | Path, group_number: int = 1) -> None:
    groups = load_review(str(manifest))["groups"]
    rows = next(group["items"] for group in groups if group["group_number"] == group_number)

    def those(suggestion: str) -> list[str]:
        return [row["file_path"] for row in rows if row["suggestion"] == suggestion]

    decide_group(
        str(manifest),
        [row["file_path"] for row in rows],
        delete_paths=those("delete"),
        lock_paths=those("keep"),
    )
