"""scripts/measure_preview_requests.py: its numbers decide whether a queue is built (#887).

It wraps the way the app opens a photo. When that changes, the script must say so, or see it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image
from pillow_heif import from_pillow

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_preview_requests.py"


def _run(photos: Path, out: Path, temporary: Path, *more: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--folder", str(photos), "--out", str(out), *more],
        env={**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temporary))},
        capture_output=True, text=True, timeout=120, check=False,
    )


def test_a_result_that_cannot_be_written_is_said_before_any_photo_is_read(tmp_path):
    """The photos can be read only once, so the numbers would be lost."""
    done = _run(tmp_path, tmp_path / "no such folder" / "result.json", tmp_path)
    assert done.returncode != 0
    assert "--out cannot be written" in done.stderr


def test_it_counts_what_the_server_reads_and_names_no_photo(tmp_path):
    photos = tmp_path / "somebody"
    temporary = tmp_path / "temporary"
    photos.mkdir()
    temporary.mkdir()
    noise = np.random.default_rng(1).integers(0, 255, (600, 800, 3), dtype=np.uint8)
    picture = Image.fromarray(noise)
    for number in range(48):
        if number % 2:
            from_pillow(picture).save(photos / f"private{number:02}.heic")
        else:
            picture.save(photos / f"private{number:02}.jpg")
    # In the second round, among the photos of a grid: there each one is looked at.
    (photos / "private47.heic").write_bytes(b"damaged")
    before = {file.name: file.read_bytes() for file in photos.iterdir()}
    out = tmp_path / "result.json"

    # Two rounds with three photos: 3 photos x 4 tasks x 2 ways each.
    done = _run(photos, out, temporary, "--photos", "3", "--rounds", "2")

    assert done.returncode == 0, done.stderr
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["rounds_left_out"] == 1
    assert "1 of 2 rounds" in done.stdout
    assert {numbers["pictures"] for numbers in result["tasks"]["grid 512"].values()} == {3}
    for ways in result["tasks"].values():
        assert ways["one"]["photos_read_at_once"] == 1
    # Nobody drops a picture of the grid, so each photo is read once and to its end.
    assert result["photos_heic"] == 24
    in_grids = [runs[0]["server"]["bytes_read"] for runs in result["runs"]["grid 512"].values()]
    assert sum(in_grids) == sum(len(before[name]) for name in sorted(before)[18:24])
    for text in (done.stdout + done.stderr, out.read_text(encoding="utf-8")):
        assert "private" not in text and "somebody" not in text and str(tmp_path) not in text
    assert {file.name: file.read_bytes() for file in photos.iterdir()} == before
    assert list(temporary.iterdir()) == []
