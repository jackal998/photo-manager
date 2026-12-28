"""Execute knows the Recycle Bins: nothing is gone for good unless the user agreed to it.

The same rules as in the simple way (tests/test_cleaning.py, R-CLEAN-2), for the full window.
A folder stands for a drive here: "D", "NAS" and "STICK" below the folder of the list.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from app.web.main import create_app
from core.app_service import bin_room, execute_places, execute_service
from core.app_service.execute_service import execute_decisions, look_before_execute
from core.app_service.review_service import saved_list_state
from infrastructure import delete_service, deleted_places
from infrastructure.deleted_places import BIN, GONE, NAS_BIN, DriveBin
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

BINS = {"D": DriveBin(BIN), "NAS": DriveBin(NAS_BIN), "STICK": DriveBin(GONE)}


class Drives:
    """A list of marked files, by their names, on three drives; and what is in the bin."""

    def __init__(self, folder: Path, monkeypatch) -> None:
        self.folder = folder
        self.path = str(folder / "m.sqlite")
        self.bin = folder / "thrown away"
        self.bin.mkdir()
        self.bins = dict(BINS)
        self._monkeypatch = monkeypatch
        monkeypatch.setattr(execute_places, "drive_of", self.drive_of)
        monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: self.bins[drive])
        monkeypatch.setattr(deleted_places, "bin_used", lambda drive: sum(f.stat().st_size for f in self.bin.iterdir()))
        monkeypatch.setattr(delete_service, "send2trash", lambda path: shutil.move(path, self.bin))
        monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 0)
        monkeypatch.setattr(bin_room, "_PAUSE_PER_LOOK", 0)

    def drive_of(self, path: str) -> str:
        return Path(path).relative_to(self.folder).parts[0]

    def write(self, *names: str, **sizes: int) -> Drives:
        """Files marked for delete, 50 bytes each or as in ``sizes`` (by the name without its end),
        in one group with a file that stays."""
        rows = []
        for name in ("D/kept.jpg", *names):
            file = self.folder / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(b"x" * sizes.get(file.stem, 50))
            rows.append(ManifestRow(
                source_path=str(file), source_label="s", action="", source_hash=name, phash=None,
                hamming_distance=None, duplicate_of=None, reason="", group_id="g",
                file_size_bytes=file.stat().st_size, score=0.5,
                content_identifier="live" if "live" in name else None,
            ))
        write_manifest(rows, Path(self.path), keepers=set(),
                       non_keepers_for_delete={row.source_path for row in rows[1:]}, folders=[])
        return self

    def on_disk(self) -> set[str]:
        return {f"{f.parent.name}/{f.name}" for f in self.folder.rglob("*.*") if f.parent not in (self.bin, self.folder)}

    def execute(self, **more) -> dict[str, str]:
        """Why each file that is still there stays."""
        answer = execute_decisions(self.path, allowed_roots=[str(self.folder)], **more)
        return {Path(path).relative_to(self.folder).as_posix(): reason for path, reason in answer["failed"]}

    def asked(self) -> dict:
        return look_before_execute(self.path, None, [str(self.folder)])["drives"]

    def when_gone(self, name: str, change) -> None:
        """``change`` happens right after this file went."""
        def move(path: str) -> None:
            shutil.move(path, self.bin)
            if Path(path).name == name:
                change()
        self._monkeypatch.setattr(delete_service, "send2trash", move)


@pytest.fixture
def drives(tmp_path, tmp_path_factory, monkeypatch) -> Drives:
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path_factory.mktemp("data")))
    return Drives(tmp_path, monkeypatch)


@pytest.fixture
def client(drives):
    app = create_app()
    with TestClient(app) as client:
        app.state.allowed_roots = [drives.folder]
        yield client


# --------------------------------------------------------------- gone for good


def test_a_file_without_a_bin_stays_until_its_drive_is_named(client, drives):
    """Catches: "Recycle Bin", says the window, and the only copy on a stick is gone for good."""
    drives.write("D/a.jpg", "STICK/b.jpg", "STICK/c.jpg")
    body = {"manifest_path": drives.path, "shown_state": saved_list_state(drives.path)}
    answer = client.post("/api/execute", json=body).json()
    assert drives.on_disk() == {"D/kept.jpg", "STICK/b.jpg", "STICK/c.jpg"}
    assert {reason for _, reason in answer["failed"]} == {"no_bin"}
    [group] = answer["groups"]
    assert [row["user_decision"] for row in group["items"]].count("delete") == 2, "they keep their mark"

    body = {"manifest_path": drives.path, "for_good": ["STICK"]}
    assert client.post("/api/execute", json=body).json()["failed"] == []
    assert drives.on_disk() == {"D/kept.jpg"}


def test_no_request_can_go_past_the_recycle_bin(client, drives):
    """Catches: an old field of the request deletes at once and for good, on every drive."""
    drives.write("D/a.jpg")
    client.post("/api/execute", json={"manifest_path": drives.path, "recycle": False})
    assert [file.name for file in drives.bin.iterdir()] == ["a.jpg"]


# ------------------------------------------------------------------ the question


def test_the_question_tells_what_execute_then_does(client, drives):
    drives.bins["D"] = DriveBin(BIN, 200)
    drives.write("D/a.jpg", "D/huge.mov", "D/z.jpg", "NAS/n.jpg", "STICK/s.jpg", huge=5000)
    answer = client.post("/api/execute/question", json={"manifest_path": drives.path})
    assert answer.json() == {"drives": {
        "D": {"kind": "bin", "files": 2, "bytes": 100, "waiting_files": 1, "waiting_bytes": 5000, "is_known": True},
        "NAS": {"kind": "nas_bin", "files": 1, "bytes": 50, "waiting_files": 0, "waiting_bytes": 0, "is_known": True},
        "STICK": {"kind": "gone", "files": 1, "bytes": 50, "waiting_files": 0, "waiting_bytes": 0, "is_known": True},
    }}
    assert len(drives.on_disk()) == 6, "it only asks"
    assert drives.execute() == {"D/huge.mov": "no_room", "STICK/s.jpg": "no_bin"}
    assert drives.on_disk() == {"D/kept.jpg", "D/huge.mov", "STICK/s.jpg"}


def test_the_question_is_about_the_chosen_files_inside_the_folders_only(client, drives):
    """Catches: a list from somewhere else makes Windows sign in at a network place it names."""
    drives.write("D/a.jpg", "D/b.jpg", "NAS/n.jpg")
    client.app.state.allowed_roots = [drives.folder / "D", Path(drives.path)]
    asked = client.post("/api/execute/question", json={"manifest_path": drives.path}).json()["drives"]
    assert {drive: row["files"] for drive, row in asked.items()} == {"D": 2}
    one = {"manifest_path": drives.path, "scope_paths": [str(drives.folder / "D/a.jpg")]}
    assert client.post("/api/execute/question", json=one).json()["drives"]["D"]["files"] == 1


def test_a_bin_of_which_nobody_can_say_how_full_it_is_takes_nothing(drives, monkeypatch):
    drives.bins["D"] = DriveBin(BIN, 1000)
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: None)
    drives.write("D/a.jpg")
    assert (drives.asked()["D"]["waiting_files"], drives.asked()["D"]["is_known"]) == (1, False)
    assert drives.execute() == {"D/a.jpg": "no_room"}


# ------------------------------------------------------------------- the room


def test_what_has_no_room_stays_and_goes_once_the_bin_is_empty(drives):
    """Catches: Windows makes room and deletes for good what the user threw away last week."""
    drives.bins["D"] = DriveBin(BIN, 160)
    (drives.bin / "thrown away last week.txt").write_bytes(b"x" * 50)
    drives.write("D/1.jpg", "D/2.jpg", "D/3.jpg")
    assert drives.execute() == {"D/3.jpg": "no_room"}
    for file in drives.bin.iterdir():
        file.unlink()
    assert drives.execute() == {}
    assert drives.on_disk() == {"D/kept.jpg"}


@pytest.mark.parametrize("names", [
    pytest.param(("D/live.jpg", "D/live.mov"), id="the clip has no room"),
    pytest.param(("D/live.heic", "D/live.jpg", "D/live.mov"), id="two photos share a clip"),
])
def test_a_live_photo_without_room_for_all_of_it_stays_whole(drives, names):
    """Catches: the photo takes the last room and goes, and its clip is left alone."""
    drives.bins["D"] = DriveBin(BIN, 50 * len(names) - 10)
    drives.write(*names, "D/z.jpg")
    failed = drives.execute()
    assert set(failed) == set(names) and set(failed.values()) == {"no_room"}
    assert drives.on_disk() == {"D/kept.jpg", *names}


def test_a_photo_that_is_a_link_out_of_the_folders_stops_nothing_else(drives, monkeypatch):
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/live.jpg", "D/live.mov", "D/z.jpg")
    monkeypatch.setattr(execute_service, "is_under_roots", lambda path, roots: not path.endswith("live.jpg"))
    assert drives.execute() == {"D/live.jpg": "outside_allowed_roots", "D/live.mov": "clip_photo_not_deleted"}
    assert drives.on_disk() == {"D/kept.jpg", "D/live.jpg", "D/live.mov"}


def test_a_file_that_has_grown_since_the_scan_counts_as_it_is_now(drives):
    """Catches: it is larger than the bin by now, and Windows deletes it for good at once."""
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/a.mov", "D/b.jpg")
    (drives.folder / "D/a.mov").write_bytes(b"x" * 5000)
    assert drives.execute() == {"D/a.mov": "no_room"}


def test_a_bin_made_smaller_meanwhile_takes_no_file_that_is_larger(drives, monkeypatch):
    """Catches: Windows deletes a file that is larger than the bin for good at once."""
    monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 60)
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/1.jpg", "D/2.mov", "D/3.jpg", **{"2": 500})
    drives.when_gone("1.jpg", lambda: drives.bins.update(D=DriveBin(BIN, 200)))
    assert drives.execute() == {"D/2.mov": "no_room"}


def test_a_photo_goes_when_its_clip_is_gone_already(drives):
    drives.bins["D"] = DriveBin(BIN, 60)
    drives.write("D/live.jpg", "D/live.mov")
    (drives.folder / "D/live.mov").unlink()
    assert drives.execute() == {}
    assert drives.on_disk() == {"D/kept.jpg"}


def test_a_bin_that_another_program_fills_meanwhile_takes_nothing_more(drives):
    drives.bins["D"] = DriveBin(BIN, 200)
    drives.write("D/1.jpg", "D/2.jpg")
    drives.when_gone("1.jpg", lambda: (drives.bin / "by another program").write_bytes(b"x" * 120))
    assert drives.execute() == {"D/2.jpg": "no_room"}


def test_execute_does_not_ask_how_full_a_bin_is_for_each_file(drives, monkeypatch):
    """Catches: with 10,000 files in the bin, each of the next ones waits for a second."""
    drives.bins["D"] = DriveBin(BIN, 100_000)
    monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 60)
    asked = []
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: asked.append(drive) or 0)
    drives.write(*(f"D/{n}.jpg" for n in range(9)))
    assert drives.execute() == {}
    assert len(asked) == 1


# ------------------------------------------------- a bin that is not there any more


@pytest.mark.parametrize("drive", ["NAS", "D"])
def test_a_bin_turned_off_while_files_go_ends_it_for_that_drive(drives, drive):
    """Catches: the recycle folder of the NAS is switched off, and thousands of files are gone for good."""
    other = "D" if drive == "NAS" else "NAS"
    drives.write(f"{drive}/1.jpg", f"{drive}/2.jpg", f"{drive}/3.jpg", f"{other}/z.jpg")

    drives.when_gone("1.jpg", lambda: drives.bins.update({drive: DriveBin(GONE)}))
    assert drives.execute() == {f"{drive}/2.jpg": "no_bin", f"{drive}/3.jpg": "no_bin"}
    assert drives.on_disk() == {"D/kept.jpg", f"{drive}/2.jpg", f"{drive}/3.jpg"}


def test_a_bin_turned_off_since_the_question_keeps_the_files(drives):
    drives.write("NAS/1.jpg")
    assert drives.asked()["NAS"]["kind"] == "nas_bin"
    drives.bins["NAS"] = DriveBin(GONE)
    assert drives.execute() == {"NAS/1.jpg": "no_bin"}


def test_a_drive_that_does_not_answer_keeps_its_files_also_when_it_is_named(client, drives, monkeypatch):
    """Catches: the NAS sleeps, so it is taken for a drive without a bin; one tick, and what
    would have gone to its recycle folder is gone for good."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.2)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: time.sleep(1) if drive == "NAS" else drives.bins[drive])
    drives.write("D/a.jpg", "NAS/1.jpg", "NAS/2.jpg")
    assert (drives.asked()["NAS"]["kind"], drives.asked()["NAS"]["files"]) == ("away", 2)
    # It wakes up while the files go: the user was still not told what becomes of them.
    drives.when_gone("a.jpg", lambda: monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE)))
    answer = client.post("/api/execute", json={"manifest_path": drives.path, "for_good": ["NAS"]}).json()
    assert {reason for _, reason in answer["failed"]} == {"away"}
    assert drives.on_disk() == {"D/kept.jpg", "NAS/1.jpg", "NAS/2.jpg"}


def test_a_drive_that_does_not_answer_while_files_go_keeps_them(drives, monkeypatch):
    """Catches: no answer is taken for "go on". And each of the next files waits for it again."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.2)
    drives.write("NAS/1.jpg", "NAS/2.jpg", "NAS/3.jpg", "NAS/4.jpg")
    asked = []

    def silent(drive):
        asked.append(drive)
        time.sleep(1)

    drives.when_gone("1.jpg", lambda: monkeypatch.setattr(deleted_places, "drive_bin", silent))
    assert set(drives.execute().values()) == {"away"}
    assert len(drives.on_disk()) == 4 and len(asked) == 1


def test_the_clip_of_a_photo_that_stays_for_its_bin_stays_too(drives):
    drives.write("D/1.jpg", "NAS/live.jpg", "NAS/live.mov")
    drives.when_gone("1.jpg", lambda: drives.bins.update(NAS=DriveBin(GONE)))
    assert set(drives.execute()) == {"NAS/live.jpg", "NAS/live.mov"}


def test_the_place_is_looked_at_after_all_else(drives, monkeypatch):
    """Catches: the record of deleted files reads a large video first, and the bin is turned off
    in these seconds."""
    from core.app_service.deleted_files import DeletedFiles
    drives.write("NAS/1.jpg")

    def slow(self, path):
        drives.bins["NAS"] = DriveBin(GONE)
        return True

    monkeypatch.setattr(DeletedFiles, "is_written", slow)
    assert drives.execute() == {"NAS/1.jpg": "no_bin"}


def test_a_file_that_is_locked_while_it_is_written_down_takes_no_room_in_the_bin(drives, monkeypatch):
    """Catches: the bin has room for one file, the locked one is counted in, and the other stays."""
    from core.app_service.deleted_files import DeletedFiles
    drives.write("D/1.jpg", "D/2.jpg")
    # At the start there is room for both. Then another program takes the room of one.
    drives.bins["D"] = DriveBin(BIN, 110)
    really = DeletedFiles.is_written

    def slow(self, path):
        if path.endswith("1.jpg"):
            (drives.bin / "by another program").write_bytes(b"x" * 50)
            with closing(sqlite3.connect(drives.path)) as conn, conn:
                conn.execute("UPDATE migration_manifest SET is_locked = 1 WHERE source_path = ?", (path,))
        return really(self, path)

    monkeypatch.setattr(DeletedFiles, "is_written", slow)
    assert drives.execute() == {"D/1.jpg": "locked_meanwhile"}
    assert drives.on_disk() == {"D/kept.jpg", "D/1.jpg"}


def test_an_error_in_the_look_at_the_drives_stops_execute(drives, monkeypatch):
    """Before the first file nothing goes; in the middle, nothing more."""
    def broken(names):
        raise RuntimeError("can't start new thread")

    drives.write("D/1.jpg", "D/2.jpg", "D/3.jpg")
    with monkeypatch.context() as at_the_start:
        at_the_start.setattr(execute_places, "drive_bins", broken)
        with pytest.raises(RuntimeError, match="new thread"):
            drives.execute()
    assert len(drives.on_disk()) == 4

    drives.when_gone("1.jpg", lambda: monkeypatch.setattr(bin_room, "drive_bins", broken))
    assert drives.execute() == {"D/2.jpg": "stopped_in_doubt"}
    assert drives.on_disk() == {"D/kept.jpg", "D/2.jpg", "D/3.jpg"}
