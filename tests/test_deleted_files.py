"""The record of deleted files (docs/deleted-files.md). No file may go without a line in it."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

import pytest

from core.app_service import cleaning
from core.app_service.deleted_files import record_path
from core.app_service.review_service import set_decisions
from infrastructure import delete_service, housekeeping
from infrastructure.copies_facts import SAME_FILE, SMALLER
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
    shelf = make({"京都 IMG_1.jpg": ("a.jpg", SAME_FILE), "small.jpg": ("a.jpg", SMALLER)}, suggested=("small.jpg",))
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
    assert files["small.jpg"]["copy"] == "smaller"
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
    shelf = make({name: ("a.jpg", SAME_FILE) for name in ("b.jpg", "c.jpg", "d.jpg", "e.jpg", "f.jpg")})
    os.remove(shelf.full("d.jpg"))
    progress = cleaning.Progress(shelf.list, 5)

    def look(pair):
        if pair.copy.file_path.endswith("e.jpg"):
            progress.stop.set()
        return "file_changed" if pair.copy.file_path.endswith("c.jpg") else None

    shelf.clear(progress=progress, look=look)
    ends = {name: (one["end"], one["reason"]) for name, one in _files().items()}
    assert ends == {
        "b.jpg": ("gone", None), "c.jpg": ("stayed", "file_changed"),
        "d.jpg": ("stayed", "missing"), "e.jpg": ("gone", None), "f.jpg": ("stayed", "stopped"),
    }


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


def test_the_hash_is_that_of_the_file_that_went(make):  # noqa: F811
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    Path(shelf.full("b.jpg")).write_bytes(b"edited since the scan")
    now = compute_sha256(shelf.folder / "b.jpg")
    shelf.execute()
    assert (_files()["b.jpg"]["sha256"], _files()["b.jpg"]["bytes"]) == (now, 21)


def test_a_reader_finds_the_file_that_is_there_now(make):  # noqa: F811
    """The file that stayed the first time goes the next time, from another list."""
    first = make({"b.jpg": ("a.jpg", SAME_FILE)})
    first.clear()
    make({"a.jpg": ("z.jpg", SAME_FILE)}).clear()
    gone = {one["sha256"]: one for one in _files().values() if one["end"] == "gone"}
    at = _files()["b.jpg"]["stays"]
    while at["sha256"] in gone:
        at = gone[at["sha256"]]["stays"]
    assert Path(at["path"]).name == "z.jpg"


def test_the_cleanup_of_old_files_leaves_it_alone(make, monkeypatch):  # noqa: F811
    make({"b.jpg": ("a.jpg", SAME_FILE)}).clear()
    before = record_path().read_bytes()
    os.utime(record_path(), (0, 0))
    root = record_path().parent.parent
    housekeeping.trim_logs(root / "logs", root / "delete_logs")
    housekeeping.trim_cache(root)
    assert record_path().read_bytes() == before
