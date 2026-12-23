"""core.app_service.path_safety — which files a bulk mark may touch."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.app_service import path_safety
from core.app_service.path_safety import files_under_roots


def test_only_files_below_a_root_are_kept(tmp_path):
    root, other = tmp_path / "photos", tmp_path / "photos2"
    inside = [str(root / "a.jpg"), str(root / "2020" / "b.jpg")]
    outside = [
        str(other / "c.jpg"),  # shares the beginning of the name
        str(root / ".." / "photos2" / "d.jpg"),
        str(root / ".."),
        str(root / "x\0.jpg"),
        "",
    ]
    assert files_under_roots([outside[0], *inside, *outside[1:]], [str(root)]) == inside
    assert files_under_roots(inside, []) == []


def test_a_folder_that_matches_by_name_costs_no_disk_access(tmp_path, monkeypatch):
    """Catches: every file is looked up again. On a network drive, marking some
    thousands of files then takes minutes."""
    monkeypatch.setattr(path_safety, "is_under_roots", lambda *_: pytest.fail("asked the disk"))
    paths = [str(tmp_path / f"{n}.jpg") for n in range(5)]
    assert files_under_roots(paths, [str(tmp_path)]) == paths


def test_a_root_with_another_name_is_resolved_once_per_folder(tmp_path, monkeypatch):
    """A mapped drive and its network path: the names differ, the folder is the same."""
    asked = []
    monkeypatch.setattr(path_safety, "is_under_roots", lambda folder, roots: asked.append(folder) or True)
    paths = [str(tmp_path / f"{n}.jpg") for n in range(5)]
    assert files_under_roots(paths, [str(tmp_path / "other name")]) == paths
    assert asked == [str(tmp_path)]


def test_a_whole_drive_as_root(tmp_path):
    drive = Path(tmp_path).anchor or os.sep
    assert files_under_roots([str(tmp_path / "a.jpg")], [drive]) == [str(tmp_path / "a.jpg")]
