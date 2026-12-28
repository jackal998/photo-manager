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


def test_it_counts_what_the_server_reads_and_names_no_photo(tmp_path):
    photos = tmp_path / "somebody"
    temporary = tmp_path / "temporary"
    photos.mkdir()
    temporary.mkdir()
    noise = np.random.default_rng(1).integers(0, 255, (600, 800, 3), dtype=np.uint8)
    picture = Image.fromarray(noise)
    for number in range(24):
        if number % 2:
            from_pillow(picture).save(photos / f"private{number:02}.heic")
        else:
            picture.save(photos / f"private{number:02}.jpg")
    before = {file.name: file.read_bytes() for file in photos.iterdir()}
    out = tmp_path / "result.json"

    # One round with three photos: 3 photos x 4 tasks x 2 ways.
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--folder", str(photos), "--out", str(out), "--photos", "3", "--rounds", "1"],
        env={**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temporary))},
        capture_output=True, text=True, timeout=120, check=False,
    )

    assert done.returncode == 0, done.stderr
    result = json.loads(out.read_text(encoding="utf-8"))
    for ways in result["tasks"].values():
        assert [numbers["not_shown"] for numbers in ways.values()] == [0, 0]
        assert ways["one"]["photos_read_at_once"] == 1
    # Nobody drops a picture of the grid, so each photo is read once and to its end.
    assert result["photos_heic"] == 12
    in_grids = [sum(run["server"]["bytes_read"] for run in ways) for ways in result["runs"]["grid 512"].values()]
    assert sum(in_grids) == sum(len(before[name]) for name in sorted(before)[-6:])
    for text in (done.stdout + done.stderr, out.read_text(encoding="utf-8")):
        assert "private" not in text and "somebody" not in text and str(tmp_path) not in text
    assert {file.name: file.read_bytes() for file in photos.iterdir()} == before
    assert list(temporary.iterdir()) == []
