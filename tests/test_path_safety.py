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


def _count_resolves(monkeypatch):
    seen = []
    real = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: (seen.append(str(self)), real(self, *a, **k))[1])
    return seen


@pytest.mark.parametrize("spell", [str, str.upper])
def test_one_picture_does_not_ask_the_disk_about_every_folder(tmp_path, monkeypatch, spell):
    """A list has hundreds of folders, and each one asked over a network costs time."""
    from app.web.routes._path_guard import validate_under_roots

    roots = [tmp_path / f"f{i:03d}" for i in range(300)]
    roots[250].mkdir()
    picture = roots[250] / "a.jpg"
    picture.write_bytes(b"x")
    seen = _count_resolves(monkeypatch)

    validate_under_roots(spell(str(picture)) if os.name == "nt" else str(picture), roots)

    assert seen in ([], [str(roots[250])]), seen[:5]


def test_a_picture_outside_every_folder_is_still_refused(tmp_path):
    inside, outside = tmp_path / "in", tmp_path / "in-other"
    inside.mkdir()
    outside.mkdir()
    for path in (outside / "a.jpg", inside / ".." / "in-other" / "a.jpg"):
        assert not path_safety.is_under_roots(str(path), [str(inside)])


def test_a_link_out_of_a_folder_is_refused_although_its_name_matches(tmp_path):
    inside, outside = tmp_path / "in", tmp_path / "out"
    inside.mkdir()
    outside.mkdir()
    if os.name == "nt":  # a junction needs no special right, a symlink does
        import _winapi

        _winapi.CreateJunction(str(outside), str(inside / "link"))
    else:
        (inside / "link").symlink_to(outside, target_is_directory=True)

    (outside / "a.jpg").write_bytes(b"x")

    assert path_safety.is_under_roots(str(outside / "a.jpg"), [str(outside)])
    assert not path_safety.is_under_roots(str(inside / "link" / "a.jpg"), [str(inside)])


def test_a_linked_folder_that_is_allowed_itself_serves_its_pictures(tmp_path):
    """The usual mapped drive or junction: the root is a link, its files are not."""
    from app.web.routes._path_guard import validate_under_roots

    real, link = tmp_path / "real", tmp_path / "link"
    real.mkdir()
    (real / "a.jpg").write_bytes(b"x")
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(real), str(link))
    else:
        link.symlink_to(real, target_is_directory=True)

    # The real place, as before: the thumbnails kept on disk are found by it.
    assert validate_under_roots(str(link / "a.jpg"), [link]) == (real / "a.jpg").resolve()
