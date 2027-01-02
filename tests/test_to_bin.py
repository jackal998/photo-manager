"""Windows itself says whether a file goes to its Recycle Bin (infrastructure.to_bin)."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread

import pytest

from infrastructure.delete_service import GONE_FOR_GOOD, NO_BIN_HERE, DeleteService
from infrastructure import to_bin as module
from infrastructure.to_bin import GoneForGood, NoBinForIt, to_bin

on_windows = pytest.mark.skipif(
    sys.platform != "win32", reason="asks Windows itself; elsewhere no test says what its bin does"
)


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"a photo")
    return path


@pytest.fixture
def path_without_a_bin(tmp_path: Path) -> str:
    """A file whose path is too long for the bin of Windows, on a disk that has one."""
    folder = os.path.join(str(tmp_path), *["d" * 60] * 5)
    os.makedirs("\\\\?\\" + folder)
    path = os.path.join(folder, "photo.jpg")
    with open("\\\\?\\" + path, "wb") as file:
        file.write(b"a photo")
    return path


def _is_there(path: str) -> bool:
    return os.path.exists("\\\\?\\" + path)


def _empty(place: str) -> None:
    """Take the file of this test out of the bin again, with the note that lies beside it."""
    os.remove(place)
    folder, name = os.path.split(place)
    note = os.path.join(folder, "$I" + name[2:])
    if os.path.exists(note):
        os.remove(note)


@on_windows
def test_a_file_lies_in_the_bin_and_the_app_knows_where(photo):
    place = to_bin(str(photo))

    assert not photo.exists()
    assert place is not None and Path(place).read_bytes() == b"a photo"
    _empty(place)


@on_windows
def test_a_file_that_windows_would_delete_for_good_stays(path_without_a_bin):
    with pytest.raises(NoBinForIt):
        to_bin(path_without_a_bin)

    assert _is_there(path_without_a_bin)


@on_windows
def test_it_goes_when_the_user_agreed_to_lose_it(path_without_a_bin):
    assert to_bin(path_without_a_bin, may_be_for_good=True) is None

    assert not _is_there(path_without_a_bin)


@on_windows
def test_a_drive_letter_for_a_folder_has_no_bin(photo):
    """SUBST looks like a disk of this computer, and Windows deletes for good there."""
    letter = next(f"{one}:" for one in "QRSTUVWXY" if not os.path.exists(f"{one}:\\"))
    subprocess.run(["subst", letter, str(photo.parent)], check=True)
    try:
        with pytest.raises(NoBinForIt):
            to_bin(f"{letter}\\{photo.name}")
    finally:
        subprocess.run(["subst", letter, "/D"], check=True)

    assert photo.exists()


@on_windows
def test_a_file_that_is_only_online_stays(photo):
    """OneDrive marks so what it took off the disk. Its bin is on the web, if it has one."""
    subprocess.run(["attrib", "+O", str(photo)], check=True)

    with pytest.raises(NoBinForIt):
        to_bin(str(photo))

    assert photo.exists()


@on_windows
def test_an_open_file_keeps_the_reason_that_the_app_can_explain(photo):
    with open(photo, "rb"):
        result = DeleteService().delete_to_recycle([str(photo)])

    assert result.failed == [(str(photo), "file is in use by another process")]
    assert photo.exists()


@on_windows
def test_a_question_of_windows_in_the_middle_of_a_delete_gets_a_no():
    """Catches: a disk is pulled out, Windows asks whether to empty its bin, and Execute waits
    for an answer without end."""
    answers = []

    def ask() -> None:
        button = ctypes.c_int()
        yes_and_no = 0x2 | 0x4
        with module._no_to_every_question("photo.jpg"):
            error = ctypes.WinDLL("comctl32").TaskDialog(
                None, None, "Recycle Bin", "A question of a test", None, yes_and_no, None, ctypes.byref(button)
            )
        answers.append((error, button.value))

    asker = Thread(target=ask, daemon=True)
    asker.start()
    asker.join(20)

    assert answers == [(0, 7)]  # IDNO


@pytest.mark.parametrize(
    ("refusal", "reason"), [(NoBinForIt, NO_BIN_HERE), (GoneForGood, GONE_FOR_GOOD)]
)
def test_without_a_bin_no_other_spelling_of_the_path_is_tried(photo, monkeypatch, refusal, reason):
    """A second try would delete it for good, or say of a file that is gone that it was never there."""
    tried = []

    def refuse(path):
        tried.append(path)
        raise refusal(None, "no", path)

    monkeypatch.setattr("infrastructure.delete_service.send2trash", refuse)

    result = DeleteService().delete_to_recycle([str(photo)])

    assert (result.success_paths, result.failed) == ([], [(str(photo), reason)])
    assert len(tried) == 1


@pytest.mark.parametrize(
    ("answer", "reason"), [(NoBinForIt, NO_BIN_HERE), (GoneForGood, GONE_FOR_GOOD)]
)
def test_what_windows_says_counts_in_the_second_try_too(photo, monkeypatch, answer, reason):
    """Catches: the file was in use for a moment, so nobody hears that the bin missed it, and the
    next files are lost as well."""
    answers = [OSError("in use"), answer(None, "no", str(photo)), OSError("not found")]

    def busy_at_first(path):
        raise answers.pop(0)

    monkeypatch.setattr("infrastructure.delete_service.send2trash", busy_at_first)

    assert DeleteService().delete_to_recycle([str(photo)]).failed == [(str(photo), reason)]


@on_windows
def test_the_service_keeps_it_too_and_says_why(path_without_a_bin):
    path = "\\\\?\\" + path_without_a_bin

    result = DeleteService().delete_to_recycle([path])

    assert (result.success_paths, result.failed) == ([], [(path, NO_BIN_HERE)])
    assert _is_there(path_without_a_bin)
