"""core.app_service.path_safety — which files a bulk mark may touch."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.app_service import path_safety
from core.app_service.path_safety import files_under_roots, split_by_roots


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


def _link(place: Path, target: Path) -> None:
    if os.name == "nt":  # a junction needs no special right, a symlink does
        import _winapi

        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target, target_is_directory=True)


def test_many_files_are_split_as_one_by_one(tmp_path):
    root, other, mapped = tmp_path / "photos", tmp_path / "photos2", tmp_path / "mapped"
    for folder in (root / "2020" / "deep", other):
        folder.mkdir(parents=True)
    _link(root / "link", other)  # leads out
    _link(mapped, root)  # leads in
    names = ("a.jpg", "..", ".", "", " ", "x\0.jpg", "no/such/folder/a.jpg")
    folders = (root, root / "2020" / "deep", root / "link", root / "link" / "below", other, mapped, root / ".." / "photos2")
    paths = ["", "  ", "a.jpg", *(f"{folder}{os.sep}{name}" for folder in folders for name in names)]
    inside, outside = split_by_roots(paths, [str(root)])
    assert inside == [path for path in paths if path_safety.is_under_roots(path, [str(root)])]
    assert outside == [path for path in paths if not path_safety.is_under_roots(path, [str(root)])]
    assert {str(root / "a.jpg"), str(mapped / "a.jpg")} <= set(inside)
    assert {str(root / "link" / "a.jpg"), str(other / "a.jpg")} <= set(outside)
    assert split_by_roots(paths, []) == ([], paths)


def test_splitting_asks_the_disk_once_for_each_folder(tmp_path, monkeypatch):
    """Catches: Skip and its Undo look up every file. That took a third of their time here,
    and far more over a network."""
    asked = []
    monkeypatch.setattr(path_safety, "is_under_roots", lambda folder, roots: asked.append(folder) or True)
    paths = [str(tmp_path / f"f{n % 2}" / f"{n}.jpg") for n in range(6)]
    assert split_by_roots(paths, [str(tmp_path)]) == (paths, [])
    assert asked == [str(tmp_path / "f0"), str(tmp_path / "f1")]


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


@pytest.mark.parametrize("path", ["\\\\evil\\share\\a.jpg", "//evil/share/a.jpg", "\\\\?\\UNC\\evil\\share\\a.jpg"])
def test_a_share_that_is_no_folder_of_the_list_is_refused_without_a_look(tmp_path, monkeypatch, path):
    """Catches: a list from somewhere else makes Windows sign in at a server of its choice."""
    from fastapi import HTTPException

    from app.web.routes._path_guard import validate_under_roots

    seen = _count_resolves(monkeypatch)
    for name in ("stat", "lstat"):
        real = getattr(os, name)
        monkeypatch.setattr(os, name, lambda one, *more, _real=real, **named: seen.append(str(one)) or _real(one, *more, **named))
    assert not path_safety.is_under_roots(path, [str(tmp_path)])
    with pytest.raises(HTTPException) as refused:
        validate_under_roots(path, [tmp_path])
    assert refused.value.status_code == 403
    assert not [one for one in seen if "evil" in one]


@pytest.mark.parametrize(("path", "is_one"), [
    ("\\\\nas\\photo\\a.jpg", True), ("//nas/photo/a.jpg", True), ("\\\\?\\UNC\\nas\\photo", True),
    ("\\\\?\\C:\\a.jpg", False), ("C:\\a.jpg", False), ("/home/a.jpg", False),
])
def test_a_share_is_known_by_its_name(path, is_one):
    assert path_safety.is_share(path) is is_one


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
