"""The record of deleted files (docs/deleted-files.md). No file may go without a line in it."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

import pytest

from core.app_service import cleaning, deleted_files
from core.app_service.deleted_files import record_path
from core.app_service.review_service import set_decisions
from infrastructure import delete_service, housekeeping
from infrastructure.copies_facts import SAME_FILE, SAME_PHOTO, SMALLER
from scanner.hasher import compute_sha256
from tests.test_cleaning import bin_folder, make  # noqa: F401  (fixtures)


def _lines() -> list[dict]:
    """As docs/deleted-files.md tells a reader to do it."""
    lines = []
    for line in record_path().read_bytes().split(b"\n"):
        try:
            lines.append(json.loads(line))
        except ValueError:
            continue
    return lines


def _files() -> dict[str, dict]:
    """The files by name, each with what became of it."""
    lines = _lines()
    ends = {line["id"]: line for line in lines if line["event"] != "going"}
    return {
        Path(line["path"]).name: {**line, "end": ends.get(line["id"], {}).get("event"),
                                  "reason": ends.get(line["id"], {}).get("reason")}
        for line in lines if line["event"] == "going"
    }


def test_the_line_is_on_the_disk_before_the_file_goes(make, monkeypatch, tmp_path_factory):  # noqa: F811
    trash = tmp_path_factory.mktemp("trash")
    shelf = make({"京都 IMG_1.jpg": ("a.jpg", SAME_FILE), "other data.jpg": ("a.jpg", SAME_PHOTO)})
    hashes = {name: compute_sha256(shelf.folder / name) for name in ("a.jpg", "京都 IMG_1.jpg")}

    def send(path):
        assert _files()[Path(path).name]["end"] is None, "written down, and not said to be gone yet"
        shutil.move(path, trash)

    monkeypatch.setattr(delete_service, "send2trash", send)
    assert shelf.clear()["files"] == 2
    files = _files()
    first = files["京都 IMG_1.jpg"]
    assert first["path"] == shelf.full("京都 IMG_1.jpg")
    assert (first["v"], first["end"], first["copy"]) == (1, "gone", "same_file")
    assert (first["sha256"], first["bytes"]) == (hashes["京都 IMG_1.jpg"], len("京都 IMG_1.jpg".encode()) * 10)
    assert first["stays"] == {"path": shelf.full("a.jpg"), "sha256": hashes["a.jpg"]}
    assert first["modified"] and first["taken"] is None
    assert files["other data.jpg"]["copy"] == "same_photo"
    assert "京都".encode() in record_path().read_bytes(), "a person can read it too"


def test_a_file_stays_when_it_cannot_be_written_down(make):  # noqa: F811
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    record_path().parent.parent.mkdir(exist_ok=True)
    record_path().parent.write_text("a file where the folder should be")
    last = shelf.clear()
    assert (last["files"], last["left"]) == (0, {"no_record": 1})
    assert shelf.on_disk() == {"a.jpg", "b.jpg"}
    record_path().parent.unlink()
    assert shelf.clear()["files"] == 1, "it is offered again"


def test_what_did_not_go_is_told_from_what_did(make):  # noqa: F811
    shelf = make(dict.fromkeys(("b.jpg", "c.jpg", "d.jpg", "e.jpg", "f.jpg"), ("a.jpg", SAME_FILE)))
    os.remove(shelf.full("d.jpg"))
    progress = cleaning.Progress(shelf.list, 5)

    def look(pair):
        if pair.copy.file_path.endswith("e.jpg"):
            progress.stop.set()
        return "file_changed" if pair.copy.file_path.endswith("c.jpg") else None

    shelf.clear(progress=progress, look=look)
    ends = {name: (one["end"], one["reason"]) for name, one in _files().items()}
    assert ends == {
        "b.jpg": ("gone", None), "c.jpg": ("stayed", "changed since the scan: not deleted"),
        "e.jpg": ("gone", None), "f.jpg": ("stayed", "stopped"),
    }, "and the one that was away was never about to go"


def test_a_crash_leaves_a_line_and_the_next_run_can_go_on(make, monkeypatch, bin_folder):  # noqa: F811
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})

    def killed(path):
        shutil.move(path, bin_folder)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(delete_service, "send2trash", killed)
        with pytest.raises(KeyboardInterrupt):
            shelf.execute()
    assert {name: one["end"] for name, one in _files().items()} == {"b.jpg": None, "c.jpg": None}
    # The power went while a line was written.
    with record_path().open("ab") as record:
        record.write(b'{"v": 1, "event": "go')
    shelf.execute()
    assert _files()["c.jpg"]["end"] == "gone"
    assert sum(line["event"] == "going" for line in _lines()) == 3, "nothing of the first run is lost"


def test_the_full_window_names_the_file_that_stays_only_when_it_is_known(make):  # noqa: F811
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "small.jpg": ("b.jpg", SMALLER)})
    shelf.execute()
    files = _files()
    # Through the copy that went at the same time.
    assert [files[name]["stays"]["path"] for name in ("b.jpg", "small.jpg")] == [shelf.full("a.jpg")] * 2
    assert files["small.jpg"]["copy"] == "smaller"

    other = make({"y.jpg": ("x.jpg", SAME_FILE), "z.jpg": ("x.jpg", SAME_FILE)})
    set_decisions(other.list, {other.full("x.jpg"): "delete", other.full("z.jpg"): ""})
    other.execute()
    files = _files()
    for name in ("x.jpg", "y.jpg"):
        assert (files[name]["end"], files[name]["stays"], files[name]["copy"]) == ("gone", None, None), name


@pytest.mark.parametrize("change", [
    lambda path: os.remove(path),
    lambda path: path.write_bytes(b"another picture"),
    lambda path: (path.write_bytes(path.read_bytes()[::-1]), os.utime(path, (0, 0))),
], ids=["gone", "another picture", "another picture of the same size"])
def test_the_full_window_names_no_file_that_does_not_stay(make, change):  # noqa: F811
    """Catches: a program looks for the copy of a lost photo where there is none."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    change(shelf.folder / "a.jpg")
    shelf.execute()
    found = _files()["b.jpg"]
    assert (found["end"], found["stays"], found["copy"]) == ("gone", None, None)


def test_the_clock_was_moved_and_the_file_still_stays(make):  # noqa: F811
    """In another time zone every file has another date than in the list."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        os.utime(shelf.folder / name, (0, 0))
    shelf.execute()
    assert [_files()[name]["stays"]["path"] for name in ("b.jpg", "c.jpg")] == [shelf.full("a.jpg")] * 2


def test_the_hash_is_that_of_the_file_that_went(make, monkeypatch, bin_folder):  # noqa: F811
    """Also when it was edited after it was written down, or keeps its size."""
    shelf = make(dict.fromkeys(("b.jpg", "c.jpg", "d.jpg"), ("a.jpg", SAME_FILE)))
    (shelf.folder / "b.jpg").write_bytes(b"edited since the scan")
    size = (shelf.folder / "d.jpg").stat().st_size
    (shelf.folder / "d.jpg").write_bytes(b"d" * size)
    os.utime(shelf.folder / "d.jpg", (0, 0))

    def send(path):
        if path.endswith("b.jpg"):
            (shelf.folder / "c.jpg").write_bytes(b"edited while the first one went")
        shutil.move(path, bin_folder)

    monkeypatch.setattr(delete_service, "send2trash", send)
    shelf.execute()
    for name in ("b.jpg", "c.jpg", "d.jpg"):
        went = bin_folder / name
        assert (_files()[name]["sha256"], _files()[name]["bytes"]) == (compute_sha256(went), went.stat().st_size), name


def test_no_hash_is_better_than_the_one_of_another_content(make, monkeypatch):  # noqa: F811
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    (shelf.folder / "b.jpg").write_bytes(b"edited since the scan")

    def in_use(path):
        raise PermissionError(13, "in use", str(path))

    monkeypatch.setattr(deleted_files, "compute_sha256", in_use)
    shelf.execute()
    found = _files()["b.jpg"]
    assert (found["end"], found["bytes"], found["sha256"]) == ("gone", 21, None)


def test_a_changed_file_is_read_when_its_turn_comes(make, monkeypatch):  # noqa: F811
    """Catches: after a move to another time zone, 50 videos are read before the first one goes."""
    shelf = make(dict.fromkeys(("b.jpg", "c.jpg", "d.jpg"), ("a.jpg", SAME_FILE)))
    for name in ("b.jpg", "c.jpg", "d.jpg"):
        os.utime(shelf.folder / name, (0, 0))
    read, before = [], []
    monkeypatch.setattr(deleted_files, "compute_sha256", lambda path: read.append(path.name) or compute_sha256(path))
    real = delete_service.send2trash
    monkeypatch.setattr(delete_service, "send2trash", lambda path: (before.append(len(read)), real(path)))
    shelf.execute()
    assert before == [1, 2, 3]


def test_a_picture_that_is_the_same_through_another_one_is_not_the_same_file(make):  # noqa: F811
    shelf = make({"b.jpg": ("m.jpg", SAME_FILE), "m.jpg": ("a.jpg", SAME_PHOTO)})
    shelf.clear()
    assert (_files()["b.jpg"]["stays"]["path"], _files()["b.jpg"]["copy"]) == (shelf.full("a.jpg"), "same_photo")


@pytest.mark.parametrize("disk", ["does not confirm", "is full"])
def test_a_file_stays_when_the_line_is_not_really_on_the_disk(make, monkeypatch, disk):  # noqa: F811
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    write = os.write

    def failing(file):
        raise OSError(5, "input/output error")

    with monkeypatch.context() as patch:
        if disk == "is full":
            patch.setattr(deleted_files.os, "write", lambda file, data: write(file, data[:40]))
        else:
            patch.setattr(deleted_files.os, "fsync", failing)
        assert shelf.clear()["left"] == {"no_record": 1}
    assert "b.jpg" in shelf.on_disk()
    assert shelf.clear()["files"] == 1
    assert _files()["b.jpg"]["end"] == "gone", "half a line does no harm to the next one"


def _where_is_it_now(path: str) -> str:
    """The steps in docs/deleted-files.md under "The file that is there now"."""
    lines = _lines()
    gone = {line["id"] for line in lines if line["event"] == "gone"}
    files = [line for line in lines if line["event"] == "going" and line["id"] in gone]
    at = max(number for number, one in enumerate(files) if one["path"] == path)
    while True:
        stays = files[at]["stays"]
        if os.path.exists(stays["path"]):
            return Path(stays["path"]).name
        at = next(n for n, one in enumerate(files) if n > at and one["sha256"] == stays["sha256"] and one["stays"])


def test_a_reader_finds_the_file_that_is_there_now(make):  # noqa: F811
    """The file that stayed the first time goes the next time, from another list. A third
    one with the same content, deleted by hand, leads nowhere."""
    make({"b.jpg": ("a.jpg", SAME_FILE)}).clear()
    b = str(make({}).folder / "b.jpg")
    third = make({"e.jpg": ("z.jpg", SAME_FILE)})
    (third.folder / "e.jpg").write_bytes((third.folder / "a.jpg").read_bytes())
    third.copies = []
    third.write({third.full("e.jpg")})
    third.execute()
    assert _where_is_it_now(b) == "a.jpg"
    make({"a.jpg": ("z.jpg", SAME_FILE)}).clear()
    assert _where_is_it_now(b) == "z.jpg"


def test_the_cleanup_of_old_files_leaves_it_alone(make, monkeypatch):  # noqa: F811
    make({"b.jpg": ("a.jpg", SAME_FILE)}).clear()
    before = record_path().read_bytes()
    os.utime(record_path(), (0, 0))
    root = record_path().parent.parent
    housekeeping.trim_logs(root / "logs", root / "delete_logs")
    housekeeping.trim_cache(root)
    assert record_path().read_bytes() == before
