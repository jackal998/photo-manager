"""Execute knows the Recycle Bins: nothing is gone for good unless the user agreed to it.

The same rules as in the simple way (tests/test_cleaning.py, R-CLEAN-2), for the full window.
A folder stands for a drive here: "D", "NAS" and "STICK" below the folder of the list.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from app.web.main import create_app
from core.app_service import bin_room, execute_service, path_safety
from core.app_service.deleted_files import record_path
from core.app_service.execute_places import PlacesOfExecute, size_on_disk
from core.app_service.execute_service import execute_decisions, look_before_execute
from core.app_service.live_clips import ClipsOfExecute
from core.app_service.review_service import saved_list_state, set_decisions, set_locks
from infrastructure import delete_service, deleted_places
from infrastructure.copies_facts import SAME_FILE, Copy
from infrastructure.deleted_places import AWAY, BIN, GONE, NAS_BIN, DriveBin
from infrastructure.to_bin import GoneForGood, NoBinForIt
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest

BINS = {"D": DriveBin(BIN), "NAS": DriveBin(NAS_BIN), "STICK": DriveBin(GONE)}


def when(file: Path) -> str:
    return datetime.fromtimestamp(file.stat().st_mtime).isoformat()


class Drives:
    """A list of marked files, by their names, on three drives; and what is in the bin."""

    def __init__(self, folder: Path, monkeypatch) -> None:
        self.folder = folder
        self.path = str(folder / "m.sqlite")
        self.bin = folder / "thrown away"
        self.bin.mkdir()
        self.bins = dict(BINS)
        self.original_of: dict[str, str] = {}  # as the scan wrote it down
        self._monkeypatch = monkeypatch
        monkeypatch.setattr(deleted_places, "drive_of", self.drive_of)
        monkeypatch.setattr(deleted_places, "_disk_of", self.drive_of, raising=False)
        monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: self.bins[drive])
        monkeypatch.setattr(deleted_places, "drive_type", lambda drive: 4 if drive == "NAS" else 3)
        monkeypatch.setattr(deleted_places, "bin_used", lambda drive: sum(f.stat().st_size for f in self.bin.iterdir()))
        monkeypatch.setattr(delete_service, "send2trash", lambda path, *agreed: shutil.move(path, self.bin))
        monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 0)
        monkeypatch.setattr(bin_room, "_PAUSE_PER_LOOK", 0)
        monkeypatch.setattr(bin_room, "_AGAIN_AFTER_S", 0, raising=False)

    def drive_of(self, path: str) -> str:
        for folder in (self.folder, self.folder.resolve()):
            if Path(path).is_relative_to(folder):
                return Path(path).relative_to(folder).parts[0]
        raise AssertionError(path)

    def write(self, *names: str, **sizes: int) -> Drives:
        """Files marked for delete, 50 bytes each or as in ``sizes`` (by the name without its end),
        in one group with a file that stays."""
        rows = []
        originals = set(self.original_of.values())
        for name in ("D/kept.jpg", *sorted(originals), *names):
            file = self.folder / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"x" * sizes.get(file.stem, 50))
            rows.append(ManifestRow(
                source_path=str(file), source_label="s", action="", source_hash=name, phash=None,
                hamming_distance=None, duplicate_of=None, reason="", group_id="g",
                file_size_bytes=file.stat().st_size, score=0.5, creation_date=when(file), mtime=when(file),
                content_identifier="live" if "live" in name else None,
            ))
        write_manifest(rows, Path(self.path), keepers=set(), folders=[],
                       non_keepers_for_delete={row.source_path for row in rows[1 + len(originals):]},
                       copies=[Copy(str(self.folder / one), str(self.folder / of), SAME_FILE, is_marked=True)
                               for one, of in self.original_of.items()])
        return self

    def on_disk(self) -> set[str]:
        return {f"{f.parent.name}/{f.name}" for f in self.folder.rglob("*.*") if f.parent not in (self.bin, self.folder)}

    def execute(self, **more) -> dict[str, str]:
        """Why each file that is still there stays."""
        answer = execute_decisions(self.path, allowed_roots=[str(self.folder)], **more)
        return {Path(path).relative_to(self.folder).as_posix(): reason for path, reason in answer["failed"]}

    def asked(self) -> dict:
        return look_before_execute(self.path, None, [str(self.folder)])["drives"]

    def unplug(self, drive: str) -> None:
        """Its files are not there any more, and it says nothing."""
        (self.folder / drive).rename(self.folder / f"unplugged {drive}")
        self.bins[drive] = DriveBin(AWAY)

    def when_gone(self, name: str, change) -> None:
        """``change`` happens right after this file went."""
        def move(path: str, *agreed: bool) -> None:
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


def test_the_lock_question_names_only_files_that_can_go(client, drives):
    """Catches: the user agrees to delete the locked photo on the stick, and it stays all the same."""
    drives.write("D/a.jpg", "D/b.jpg", "D/huge.mov", "STICK/s.jpg", "NAS/n.jpg", huge=5000)
    drives.bins |= {"D": DriveBin(BIN, 1000), "NAS": DriveBin(AWAY)}
    names = {name: str(drives.folder / name) for name in ("D/a.jpg", "D/huge.mov", "STICK/s.jpg", "NAS/n.jpg")}
    set_locks(drives.path, dict.fromkeys(names.values(), True))
    body = {"manifest_path": drives.path}
    answer = client.post("/api/execute", json=body)
    assert (answer.status_code, answer.json()["detail"]["locked_paths"]) == (409, [names["D/a.jpg"]])
    answer = client.post("/api/execute", json=body | {"for_good": ["STICK"]})
    assert set(answer.json()["detail"]["locked_paths"]) == {names["D/a.jpg"], names["STICK/s.jpg"]}
    assert len(drives.on_disk()) == 6

    assert drives.execute(confirmed_locked=[names["D/a.jpg"]]).keys() == names.keys() - {"D/a.jpg"}
    with closing(sqlite3.connect(drives.path)) as conn:
        locked = {path for (path,) in conn.execute("SELECT source_path FROM migration_manifest WHERE is_locked = 1")}
    assert locked == set(names.values()) - {names["D/a.jpg"]}, "what stays keeps its lock"


def test_no_request_can_go_past_the_recycle_bin(client, drives):
    """Catches: an old field of the request deletes at once and for good, on every drive."""
    drives.write("D/a.jpg")
    client.post("/api/execute", json={"manifest_path": drives.path, "recycle": False})
    assert [file.name for file in drives.bin.iterdir()] == ["a.jpg"]


# ------------------------------------------------------------------ the question


def test_the_question_tells_what_execute_then_does(client, drives):
    drives.bins["D"] = DriveBin(BIN, 250)
    drives.write("D/a.jpg", "D/huge.mov", "D/y.jpg", "D/z.jpg", "NAS/n.jpg", "STICK/s.jpg", huge=5000, a=100, y=100, z=100)
    nothing = {"files": 0, "bytes": 0, "waiting_files": 0, "waiting_bytes": 0, "large_files": 0, "large_bytes": 0,
               "is_known": True}
    answer = client.post("/api/execute/question", json={"manifest_path": drives.path})
    assert answer.json() == {"drives": {
        "D": nothing | {"kind": "bin", "files": 2, "bytes": 200, "waiting_files": 1, "waiting_bytes": 100,
                        "large_files": 1, "large_bytes": 5000},
        "NAS": nothing | {"kind": "nas_bin", "files": 1, "bytes": 50},
        "STICK": nothing | {"kind": "gone", "files": 1, "bytes": 50},
    }}
    assert len(drives.on_disk()) == 7, "it only asks"
    assert drives.execute() == {"D/huge.mov": "too_large", "D/z.jpg": "no_room", "STICK/s.jpg": "no_bin"}
    assert drives.on_disk() == {"D/kept.jpg", "D/huge.mov", "D/z.jpg", "STICK/s.jpg"}


def test_the_question_is_about_the_chosen_files_inside_the_folders_only(client, drives):
    """Catches: a list from somewhere else makes Windows sign in at a network place it names."""
    drives.write("D/a.jpg", "D/b.jpg", "NAS/n.jpg")
    client.app.state.allowed_roots = [drives.folder / "D", Path(drives.path)]
    asked = client.post("/api/execute/question", json={"manifest_path": drives.path}).json()["drives"]
    assert {drive: row["files"] for drive, row in asked.items()} == {"D": 2}
    one = {"manifest_path": drives.path, "scope_paths": [str(drives.folder / "D/a.jpg")]}
    assert client.post("/api/execute/question", json=one).json()["drives"]["D"]["files"] == 1


@pytest.mark.parametrize("url", ["/api/execute/question", "/api/execute"])
def test_no_path_on_a_drive_that_is_away_is_looked_at(client, drives, monkeypatch, url):
    """Catches: the NAS is off, and the window waits for it once for each of 100 files."""
    drives.write("D/a.jpg", *(f"NAS/{n}/{n}.jpg" for n in range(30)))
    skipped, locked = (str(drives.folder / f"NAS/{n}/{n}.jpg") for n in (28, 29))
    set_decisions(drives.path, {skipped: "ignore"})
    set_locks(drives.path, {locked: True})
    drives.bins["NAS"] = DriveBin(AWAY)
    looked_at = []

    def counted(real):
        def look(path, *more, **named):
            if "NAS" in Path(str(path)).parts:
                looked_at.append(path)
            return real(path, *more, **named)
        return look

    monkeypatch.setattr(os, "stat", counted(os.stat))
    monkeypatch.setattr(os, "lstat", counted(os.lstat))
    scope = [str(path) for path in drives.folder.rglob("*.jpg") if path.name != "kept.jpg"]
    looked_at.clear()
    body = {"manifest_path": drives.path, "scope_paths": scope, "confirmed_locked": [locked]}
    answer = client.post(url, json=body)
    assert answer.status_code == 200, answer.text
    assert looked_at == []
    if url == "/api/execute":
        assert [reason for _, reason in answer.json()["failed"]] == ["away"] * 29
        assert answer.json()["ignored"] == [skipped], "that touches no file"
        assert not (drives.folder / "D/a.jpg").exists()
    else:
        assert {name: row["files"] for name, row in answer.json()["drives"].items()} == {"D": 1, "NAS": 29}


@pytest.mark.parametrize("url", ["/api/execute/question", "/api/execute"])
def test_only_drives_of_the_folders_of_the_list_are_asked(client, drives, monkeypatch, url):
    """Catches: a list from somewhere else makes Windows sign in at a network place it names."""
    drives.write("D/a.jpg", "NAS/n.jpg")
    client.app.state.allowed_roots = [drives.folder / "D", Path(drives.path)]
    asked = []
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: asked.append(drive) or drives.bins[drive])
    assert client.post(url, json={"manifest_path": drives.path}).status_code == 200
    assert set(asked) == {"D"}


def test_a_bin_of_which_nobody_can_say_how_full_it_is_takes_nothing(drives, monkeypatch):
    drives.bins["D"] = DriveBin(BIN, 1000)
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: None)
    drives.write("D/a.jpg")
    assert (drives.asked()["D"]["waiting_files"], drives.asked()["D"]["is_known"]) == (1, False)
    assert drives.execute() == {"D/a.jpg": "room_unknown"}


def test_a_bin_that_says_nothing_more_is_not_called_full(drives, monkeypatch):
    """Catches: the user empties the bin as he is told to, and it does not help."""
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/1.jpg", "D/2.jpg", "D/3.jpg", "D/4.jpg", "D/5.jpg")
    drives.when_gone("1.jpg", lambda: monkeypatch.setattr(deleted_places, "bin_used", lambda drive: None))
    assert drives.execute() == {"D/4.jpg": "room_unknown", "D/5.jpg": "room_unknown"}


# ------------------------------------------------- a folder that is somewhere else


def test_a_folder_that_leads_somewhere_else_in_the_middle_keeps_its_files(drives):
    """Catches: the user agreed to the bin of the NAS, somebody changes the link, and the file
    with the same name on the stick is gone for good."""
    link(drives.folder / "D/pictures", drives.folder / "NAS")
    drives.write("D/1.jpg", "D/pictures/b.jpg", "D/pictures/c.jpg")
    shutil.copytree(drives.folder / "NAS", drives.folder / "STICK")

    def swap():
        here = drives.folder / "D/pictures"
        here.rmdir() if os.name == "nt" else here.unlink()
        link(here, drives.folder / "STICK")

    drives.when_gone("1.jpg", swap)
    assert drives.execute(for_good=["STICK"]) == dict.fromkeys(["D/pictures/b.jpg", "D/pictures/c.jpg"], "place_changed")


def test_a_folder_that_somebody_puts_a_link_in_place_of_keeps_its_files(drives):
    """Catches: only folders that were links at the start are looked at again."""
    drives.write("D/1.jpg", "D/pictures/b.jpg")
    shutil.copytree(drives.folder / "D/pictures", drives.folder / "STICK")

    def swap():
        (drives.folder / "D/pictures").rename(drives.folder / "D/before")
        link(drives.folder / "D/pictures", drives.folder / "STICK")

    drives.when_gone("1.jpg", swap)
    assert drives.execute(for_good=["STICK"]) == {"D/pictures/b.jpg": "place_changed"}
    assert (drives.folder / "STICK/b.jpg").exists()


def test_a_folder_that_does_not_say_in_time_where_it_leads_is_not_called_another(drives, monkeypatch):
    """Catches: "the folder leads to another drive", when a sleeping disk was only slow; and the
    whole wait again for each of thousands of files."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.1)
    link(drives.folder / "D/pictures", drives.folder / "NAS")
    names = [f"D/pictures/{n}.jpg" for n in range(1, 9)]
    drives.write("D/0.jpg", *names)
    looks = []

    def silent(folder):
        looks.append(folder)
        time.sleep(0.5)

    drives.when_gone("0.jpg", lambda: monkeypatch.setattr(deleted_places, "_place_of", silent))
    assert drives.execute() == dict.fromkeys(names, "away")
    assert len(looks) == 3


def test_a_folder_that_leads_to_another_disk_is_found_also_while_the_first_has_no_bin(drives):
    """Catches: the bin of C: is turned off, and "gone for good" is said of a disk that has one."""
    link(drives.folder / "D/pictures", drives.folder / "E")
    drives.bins |= {"D": DriveBin(GONE), "E": DriveBin(BIN)}
    drives.write("D/a.jpg", "D/pictures/b.jpg")
    assert {drive: row["kind"] for drive, row in drives.asked().items()} == {"D": "gone", "E": "bin"}


@pytest.mark.parametrize(("kind", "found"), [(2, "E"), (3, "E"), (4, "D")], ids=["stick", "disk", "network"])
def test_folders_are_followed_only_on_the_disks_of_this_computer(drives, monkeypatch, kind, found):
    link(drives.folder / "D/pictures", drives.folder / "E")
    drives.bins |= {"D": DriveBin(GONE), "E": DriveBin(BIN)}
    monkeypatch.setattr(deleted_places, "_volume_of", lambda place: None)
    monkeypatch.setattr(deleted_places, "drive_type", lambda drive: kind)
    path = str(drives.folder / "D/pictures/b.jpg")
    monkeypatch.setattr(deleted_places.sys, "platform", "win32")
    assert deleted_places.RealDrives([]).of(path) == found


def link(here: Path, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True)
    here.parent.mkdir(exist_ok=True)
    if os.name == "nt":  # needs no special right, a symbolic link does
        import _winapi

        _winapi.CreateJunction(str(to), str(here))
    else:
        here.symlink_to(to, target_is_directory=True)


def test_a_folder_that_leads_to_a_place_without_a_bin_goes_by_that_place(drives):
    """Catches: "to the Recycle Bin", says the window, as the path begins with C:, and the only
    copy on the NAS behind this folder is gone for good."""
    link(drives.folder / "D/pictures", drives.folder / "STICK/2020")
    (drives.folder / "STICK/2020/trip").mkdir()
    drives.write("D/a.jpg", "D/pictures/trip/b.jpg")
    asked = drives.asked()
    assert (asked["D"]["files"], asked["STICK"]["files"], asked["STICK"]["kind"]) == (1, 1, "gone")
    assert drives.execute() == {"D/pictures/trip/b.jpg": "no_bin"}
    assert drives.execute(for_good=["STICK"]) == {}


def test_a_folder_that_leads_to_another_disk_uses_the_room_of_that_disk(drives):
    """Catches: the bin of the small disk behind the folder runs over, and Windows deletes for good."""
    link(drives.folder / "D/pictures", drives.folder / "SMALL")
    drives.bins |= {"D": DriveBin(BIN, 100_000), "SMALL": DriveBin(BIN, 60)}
    drives.write("D/pictures/b.jpg", "D/pictures/c.jpg")
    assert drives.asked()["SMALL"]["waiting_files"] == 1
    assert drives.execute() == {"D/pictures/c.jpg": "no_room"}


def test_a_folder_of_which_nobody_can_say_where_it_leads_has_no_bin(drives, monkeypatch):
    link(drives.folder / "D/odd", drives.folder / "STICK")
    odd = str(drives.folder / "D/odd")
    drives.bins[odd] = DriveBin(GONE)
    drives.write("D/odd/a.jpg")
    monkeypatch.setattr(deleted_places, "_disk_of", lambda path: None)
    assert drives.asked() == {odd: {**drives.asked()[odd], "kind": "gone", "files": 1}}, "it has the name of the folder"
    assert drives.execute() == {"D/odd/a.jpg": "no_bin"}
    assert drives.execute(for_good=[odd]) == {}


def test_a_folder_that_leads_to_a_nas_that_is_away_is_asked_about_once(drives, monkeypatch):
    """Catches: each folder below it waits for the NAS again."""
    link(drives.folder / "D/nas", drives.folder / "NAS")
    drives.write(*(f"D/nas/{n}.jpg" for n in range(3)), "D/z.jpg")
    for n in range(3):
        (drives.folder / f"NAS/{n}").mkdir()
    drives.bins["NAS"] = DriveBin(AWAY)
    asked = []
    real = deleted_places.os.lstat
    monkeypatch.setattr(deleted_places.os, "lstat", lambda path: asked.append(str(path)) or real(path))
    found = deleted_places.RealDrives([])
    assert {found.of(str(drives.folder / f"D/nas/{n}/x.jpg")) for n in range(3)} == {"NAS"}
    assert not [path for path in asked if Path(path).name in ("0", "1", "2")]
    assert set(drives.execute().values()) == {"away"} and not (drives.folder / "D/z.jpg").exists()


def test_a_folder_that_leads_somewhere_on_this_computer(tmp_path):
    """The same with the answers of this computer itself, on Windows too."""
    link(tmp_path / "here", tmp_path / "there/deep")
    drives = deleted_places.RealDrives([])
    assert drives.of(str(tmp_path / "here/a.jpg")) == deleted_places.drive_of(str(tmp_path.resolve() / "a.jpg"))


def test_a_share_keeps_the_spelling_of_its_name():
    """Catches: upper case makes STRASSE of straße, which is another share, or none."""
    names = [deleted_places.one_name(name) for name in ("\\\\nas\\straße", "\\\\NAS\\Straße", "\\\\nas\\strasse", "d:", "D:")]
    assert names == ["\\\\nas\\straße", "\\\\nas\\straße", "\\\\nas\\strasse", "D:", "D:"]


# ------------------------------------------------------------------- the room


def test_it_is_known_of_each_file_what_the_user_agreed_to(drives):
    """Catches: what Windows is asked to confirm is another place than the window named."""
    drives.write("D/a.jpg", "NAS/n.jpg", "STICK/s.jpg")
    paths = [str(drives.folder / name) for name in ("D/a.jpg", "NAS/n.jpg", "STICK/s.jpg")]
    clips = ClipsOfExecute(drives.path, paths)
    places = PlacesOfExecute(paths, deleted_places.RealDrives(paths), clips, size_on_disk, for_good=["STICK"])
    assert [places.kind_of(path) for path in paths] == [BIN, NAS_BIN, GONE]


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
    drives.bins["D"] = DriveBin(BIN, 1000)
    (drives.bin / "thrown away last week.txt").write_bytes(b"x" * (1000 - 50 * len(names)))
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


def test_a_file_that_grows_while_execute_runs_is_too_large(drives):
    """Catches: Windows says "to the Recycle Bin" of a file larger than the bin, and deletes it for good."""
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/1.jpg", "D/2.mov", "D/3.jpg")
    drives.when_gone("1.jpg", lambda: (drives.folder / "D/2.mov").write_bytes(b"x" * 5000))
    assert drives.execute() == {"D/2.mov": "too_large"}


def test_a_file_that_has_grown_since_the_scan_counts_as_it_is_now(drives):
    """Catches: it is larger than the bin by now, and Windows deletes it for good at once. Or
    the bin counts as full after it, and nothing else goes."""
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/a.mov", "D/b.jpg")
    (drives.folder / "D/a.mov").write_bytes(b"x" * 5000)
    assert drives.execute() == {"D/a.mov": "too_large"}


def test_a_bin_made_smaller_meanwhile_takes_no_file_that_is_larger(drives, monkeypatch):
    """Catches: Windows deletes a file that is larger than the bin for good at once."""
    monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 60)
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/1.jpg", "D/2.mov", "D/3.jpg", **{"2": 500})
    drives.when_gone("1.jpg", lambda: drives.bins.update(D=DriveBin(BIN, 200)))
    assert drives.execute() == {"D/2.mov": "too_large"}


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


@pytest.mark.parametrize("since", ["the start", "the first file"])
def test_the_files_of_a_drive_that_is_really_away_are_not_called_missing(drives, monkeypatch, since):
    """Catches: "Files Not Found", says the window, about a whole NAS that is only switched off."""
    drives.write("NAS/1.jpg", "NAS/2.jpg", "NAS/3.jpg", "D/z.jpg")
    if since == "the start":
        drives.unplug("NAS")
    else:
        drives.when_gone("1.jpg", lambda: drives.unplug("NAS"))
    asked = []
    real = deleted_places.os.path.exists
    monkeypatch.setattr(execute_service.os.path, "exists", lambda path: asked.append(str(path)) or real(path))
    answer = execute_decisions(drives.path, allowed_roots=[str(drives.folder)])
    left = {"NAS/1.jpg", "NAS/2.jpg", "NAS/3.jpg"} - ({"NAS/1.jpg"} if since != "the start" else set())
    assert {Path(path).relative_to(drives.folder).as_posix(): why for path, why in answer["failed"]} == dict.fromkeys(left, "away")
    assert answer["missing"] == []
    assert not (drives.folder / "D/z.jpg").exists(), "the other drive goes on"
    assert sum(Path(path).name in ("2.jpg", "3.jpg") for path in asked) <= 1, "each look at a drive that is away can take long"


def test_a_folder_that_somebody_deleted_does_not_end_its_drive(drives):
    """Catches: one folder is gone since the scan, and nothing on the whole disk can go any more."""
    drives.write("D/1.jpg", "D/2.jpg")
    with closing(sqlite3.connect(drives.path)) as conn, conn:
        old = str(drives.folder / "D/1.jpg")
        conn.execute("UPDATE migration_manifest SET source_path = ? WHERE source_path = ?",
                     (str(drives.folder / "D/deleted folder/1.jpg"), old))
    answer = execute_decisions(drives.path, allowed_roots=[str(drives.folder)])
    assert (len(answer["missing"]), answer["failed"]) == (1, [])
    assert not (drives.folder / "D/2.jpg").exists()


def test_a_drive_that_answers_late_once_goes_on(drives, monkeypatch):
    """Catches: the NAS writes something for four seconds, and thousands of files wait for the next Execute."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.1)
    drives.write("NAS/1.jpg", "NAS/2.jpg")
    late = [0.3]

    def slow_once(drive):
        time.sleep(late.pop() if late else 0)
        return drives.bins[drive]

    drives.when_gone("1.jpg", lambda: monkeypatch.setattr(deleted_places, "drive_bin", slow_once))
    assert drives.execute() == {}


def test_a_drive_that_answers_only_the_second_time_is_over_after_three(drives, monkeypatch):
    """Catches: five seconds for each file, and 12,000 files take most of a day."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.1)
    drives.write(*(f"NAS/{n}.jpg" for n in range(1, 8)))
    asked = []

    def every_other(drive):
        asked.append(drive)
        time.sleep(0.3 if len(asked) % 2 else 0)
        return drives.bins[drive]

    drives.when_gone("1.jpg", lambda: monkeypatch.setattr(deleted_places, "drive_bin", every_other))
    assert drives.execute() == {f"NAS/{n}.jpg": "away" for n in range(4, 8)}
    assert len(asked) == 5


def looks_at(folder: Path, monkeypatch) -> list[str]:
    """Each look at a file in this folder from now on."""
    seen: list[str] = []

    def counted(real):
        def look(path, *more, **named):
            if str(path).startswith(str(folder)):
                seen.append(str(path))
            return real(path, *more, **named)
        return look

    monkeypatch.setattr(os, "stat", counted(os.stat))
    monkeypatch.setattr(os, "lstat", counted(os.lstat))
    return seen


@pytest.mark.parametrize("since", ["the start", "the first file"])
def test_originals_on_a_drive_that_is_away_keep_nobody_waiting(drives, monkeypatch, since):
    """Catches: the copies are on C:, the NAS with the originals is off, and Execute waits for it
    once for each copy."""
    names = [f"D/{n}.jpg" for n in range(1, 31)]
    drives.original_of = dict.fromkeys(names, "NAS/original.jpg")
    drives.write(*names)
    if since == "the start":
        drives.unplug("NAS")
    else:
        drives.when_gone("1.jpg", lambda: (seen.clear(), drives.unplug("NAS")))
    seen = looks_at(drives.folder / "NAS", monkeypatch)
    assert drives.execute() == {}
    assert len([path for path in seen if path.endswith("original.jpg")]) <= (0 if since == "the start" else 2)
    lines = [json.loads(line) for line in record_path().read_text("utf-8").splitlines()]
    last = [line for line in lines if line["event"] == "going"][-1]
    assert (last["stays"], last["copy"]) == (None, None)
    assert {line["id"] for line in lines if line["event"] == "gone"} >= {last["id"]}


def test_an_original_on_a_share_that_is_no_folder_of_the_list_is_not_looked_at(drives, monkeypatch):
    """Catches: a list from somewhere else makes Windows sign in at a network place it names."""
    drives.original_of = {"D/1.jpg": "NAS/original.jpg"}
    drives.write("D/1.jpg")
    monkeypatch.setattr(path_safety, "is_share", lambda path: "NAS" in Path(path).parts)
    seen = looks_at(drives.folder / "NAS", monkeypatch)
    execute_decisions(drives.path, allowed_roots=[str(drives.folder / "D")])
    assert seen == [] and not (drives.folder / "D/1.jpg").exists()


def test_a_clip_whose_photo_is_listed_on_a_foreign_share_stays_without_a_look_there(drives, monkeypatch):
    """Catches: the photo of a clip is looked for at the network place that a list names."""
    drives.write("D/live.jpg", "D/live.mov", "NAS/live.jpg", "NAS/live.mov")
    monkeypatch.setattr(path_safety, "is_share", lambda path: "NAS" in Path(path).parts)
    seen = looks_at(drives.folder / "NAS", monkeypatch)
    answer = execute_decisions(drives.path, allowed_roots=[str(drives.folder / "D")])
    assert seen == []
    assert dict(answer["failed"])[str(drives.folder / "D/live.mov")] == "clip_photo_not_deleted"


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
    assert len(drives.on_disk()) == 4 and len(asked) == 2, "one second try, and then it is over"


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


def test_a_lock_set_during_the_last_look_keeps_the_file(drives, monkeypatch):
    """Catches: Windows takes seconds to say how full the bin is, the user locks the photo in that
    time, and it goes all the same."""
    drives.write("D/1.jpg", "D/2.jpg")
    drives.bins["D"] = DriveBin(BIN, 1000)
    looks = []

    def slow(names):
        looks.append(names)
        if len(looks) == 2:  # the first is before the first file
            with closing(sqlite3.connect(drives.path)) as conn, conn:
                conn.execute("UPDATE migration_manifest SET is_locked = 1 WHERE source_path LIKE '%1.jpg'")
        return dict.fromkeys(names, 1000)

    monkeypatch.setattr(bin_room, "bin_rooms", slow)
    answer = execute_decisions(drives.path, allowed_roots=[str(drives.folder)])
    assert answer["failed"] == [[str(drives.folder / "D/1.jpg"), "locked_meanwhile"]]
    assert drives.on_disk() == {"D/kept.jpg", "D/1.jpg"}


def test_an_error_in_the_look_at_the_drives_stops_execute(drives, monkeypatch):
    """Before the first file nothing goes; in the middle, nothing more."""
    def broken(names):
        raise RuntimeError("can't start new thread")

    drives.write("D/1.jpg", "D/2.jpg", "D/3.jpg")
    with monkeypatch.context() as at_the_start:
        at_the_start.setattr(deleted_places, "drive_bins", broken)
        with pytest.raises(RuntimeError, match="new thread"):
            drives.execute()
    assert len(drives.on_disk()) == 4

    drives.when_gone("1.jpg", lambda: monkeypatch.setattr(bin_room, "drive_bins", broken))
    assert drives.execute() == {"D/2.jpg": "stopped_in_doubt"}
    assert drives.on_disk() == {"D/kept.jpg", "D/2.jpg", "D/3.jpg"}


def test_windows_has_the_last_word(drives, monkeypatch):
    """Catches: the drive has a bin, but Windows has none for this file, for example because its
    path is too long, and deletes it for good without a word."""
    drives.write("D/1.jpg", "D/2.jpg", "D/3.jpg")

    def move(path, may_be_for_good=False):
        if path.endswith("2.jpg") and not may_be_for_good:
            raise NoBinForIt(None, "no bin", path)
        shutil.move(path, drives.bin)

    monkeypatch.setattr(delete_service, "send2trash", move)
    assert drives.execute() == {"D/2.jpg": "no_bin_here"}
    assert drives.on_disk() == {"D/kept.jpg", "D/2.jpg"}


def test_only_where_the_user_agreed_or_a_nas_has_its_own_bin_windows_may_delete_for_good(drives, monkeypatch):
    """Windows knows nothing of the recycle folder of a NAS."""
    drives.write("D/1.jpg", "NAS/2.jpg", "STICK/3.jpg")
    allowed = {}

    def move(path, may_be_for_good=False):
        allowed[Path(path).name] = may_be_for_good
        shutil.move(path, drives.bin)

    monkeypatch.setattr(delete_service, "send2trash", move)
    assert drives.execute(for_good=["STICK"]) == {}
    assert allowed == {"1.jpg": False, "2.jpg": True, "3.jpg": True}


def test_the_first_file_that_misses_the_bin_is_the_last_that_goes(drives, monkeypatch):
    """Catches: what the app knows of the size of a bin is wrong, and one file after the other
    is gone for good."""
    drives.write("D/1.jpg", "D/2.jpg", "D/3.jpg")

    def miss(path):
        Path(path).unlink()
        raise GoneForGood(None, "not in the bin", path)

    monkeypatch.setattr(delete_service, "send2trash", miss)
    monkeypatch.setattr(deleted_places, "_have_missed", set())
    answer = execute_decisions(drives.path, allowed_roots=[str(drives.folder)])
    assert [Path(path).name for path in answer["gone_with_error"]] == ["1.jpg"]
    assert (answer["success_paths"], answer["stopped"]) == (answer["gone_with_error"], True)
    assert drives.on_disk() == {"D/kept.jpg", "D/2.jpg", "D/3.jpg"}
    assert Path(answer["past_bin"]).name == "1.jpg"
    asked = drives.asked()["D"]
    assert (asked["files"], asked["kind"]) == (2, "missed")
    assert drives.execute(for_good=["D"]) == {"D/2.jpg": "missed", "D/3.jpg": "missed"}


def test_a_file_that_missed_the_bin_ends_it_also_when_its_folder_is_gone_with_it(drives, monkeypatch):
    """Catches: nobody can look for the file, so it is called a failed delete and the next one goes."""
    drives.write("D/a/1.jpg", "D/b/2.jpg")

    def miss(path):
        shutil.rmtree(Path(path).parent)
        raise GoneForGood(None, "not in the bin", path)

    monkeypatch.setattr(delete_service, "send2trash", miss)
    monkeypatch.setattr(deleted_places, "_have_missed", set())
    answer = execute_decisions(drives.path, allowed_roots=[str(drives.folder)])
    assert Path(answer["past_bin"]).name == "1.jpg" and answer["stopped"]
    assert drives.on_disk() == {"D/kept.jpg", "b/2.jpg"}


def test_files_that_are_only_online_leave_the_room_in_the_bin_to_the_others(drives, monkeypatch):
    """Catches: files that stay anyway fill the count, so others stay as if the bin were full."""
    drives.bins["D"] = DriveBin(BIN, 1000)
    drives.write("D/cloud1.jpg", "D/cloud2.jpg", "D/x.jpg", "D/y.jpg", cloud1=600, cloud2=950)
    monkeypatch.setattr(bin_room, "is_only_online", lambda path: "cloud" in path)
    assert drives.execute() == {"D/cloud1.jpg": "no_bin_here", "D/cloud2.jpg": "no_bin_here"}


def test_a_photo_stays_when_its_clip_is_only_online(drives, monkeypatch):
    """Catches: the photo goes, and then Windows is not asked to delete the clip, so it stays alone."""
    drives.write("D/live.jpg", "D/live.mov", "D/other.jpg")
    monkeypatch.setattr(bin_room, "is_only_online", lambda path: path.endswith(".mov"))
    assert drives.execute() == {"D/live.jpg": "no_bin_here", "D/live.mov": "clip_photo_not_deleted"}
    assert drives.on_disk() == {"D/kept.jpg", "D/live.jpg", "D/live.mov"}


def test_a_yes_for_a_drive_that_has_a_bin_does_not_count(drives, monkeypatch):
    """Catches: a request that names the drive makes Windows delete for good what it would not
    take, although the window said that it goes to the bin."""
    drives.write("D/1.jpg")
    allowed = []

    def note(path, may_be_for_good=False):
        allowed.append(may_be_for_good)
        Path(path).unlink()

    monkeypatch.setattr(delete_service, "send2trash", note)
    assert drives.execute(for_good=["D"]) == {}
    assert allowed == [False]
