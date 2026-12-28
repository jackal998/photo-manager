"""One photo in five files: the best one, two copies of it, and two that were saved again
at a lower quality.

Made from qa/sandbox/near-duplicates/. **Keep best** offers the two copies only: nothing
proves that a file which was compressed again is no better than the kept one
(``R-SCAN-15``, ``R-REVIEW-9``). Used by web scenarios s72 and s75.
"""
from __future__ import annotations

import shutil
from pathlib import Path

_NEAR_DUPS = Path(__file__).resolve().parents[2] / "qa" / "sandbox" / "near-duplicates"

KEPT = "neardup_00_q95.jpg"
COPIES = ("neardup_02_copy.jpg", "neardup_03_copy.jpg")
SAVED_AGAIN = ("neardup_01_q88.jpg", "neardup_04_q65.jpg")  # the scan calls the first one EXACT


def write_two_copies(tmpdir: str) -> str:
    folder = Path(tmpdir) / "pictures"
    folder.mkdir()
    for name in (KEPT, *SAVED_AGAIN):
        shutil.copyfile(_NEAR_DUPS / name, folder / name)
    for name in COPIES:
        shutil.copyfile(_NEAR_DUPS / KEPT, folder / name)
    return str(folder)
