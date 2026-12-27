"""The simple way through the app: only a proven copy goes, and only while the other file is there."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import time

from fastapi.testclient import TestClient
import pytest

from app.web.main import create_app
from core.app_service import cleaning
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.review_service import set_decisions, set_locks
from core.app_service.scan_runner import run_pipeline
from core.services.auto_select import SMALLER_COPY_REASON, copies_of_kept
from infrastructure import delete_service, deleted_places
from infrastructure.copies_facts import SAME_FILE, SAME_PHOTO, SMALLER, Copy
from infrastructure.deleted_places import BIN, GONE, NAS_BIN, DriveBin, drive_bin
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest
from tests.test_other_shot import _photo
from tests.test_scan_runner import _SpyBus


class Shelf:
    """A folder with real files, and the list of a scan that found these copies."""

    def __init__(self, folder: Path, copies: dict[str, tuple[str, str]], suggested: tuple[str, ...] = ()) -> None:
        self.folder = folder
        self.list = str(folder / "list.sqlite")
        names = sorted({*copies, *(of for of, _ in copies.values())})
        for name in names:
            (folder / name).parent.mkdir(exist_ok=True)
            (folder / name).write_bytes(name.encode() * 10)
        self.rows = [self._row(name, name in copies) for name in names]
        self.copies = [
            Copy(self.full(name), self.full(of), why, is_marked=name not in suggested)
            for name, (of, why) in copies.items()
        ]
        self.write({self.full(name) for name in copies if name not in suggested})

    def _row(self, name: str, is_copy: bool) -> ManifestRow:
        return ManifestRow(
            source_path=self.full(name), source_label="s", action="EXACT" if is_copy else "", source_hash=name,
            phash=None, hamming_distance=None, duplicate_of=None, reason="", group_id="g",
            file_size_bytes=len(name) * 10, score=0.5 if is_copy else 0.9,
            content_identifier="live" if "live" in name else None,
        )

    def write(self, marked: set[str]) -> None:
        write_manifest(self.rows, Path(self.list), keepers=set(), non_keepers_for_delete=marked,
                       copies=self.copies, folders=[str(self.folder)])

    def full(self, name: str) -> str:
        return str(self.folder / name)

    def going(self) -> dict[str, tuple[str, str]]:
        """Name of each file that would go: the one that stays, and why."""
        pairs, _ = cleaning.find(self.list)
        return {
            self._name(one.copy.file_path): (self._name(one.stays.file_path), one.why)
            for pair in pairs if not pair.is_kept for one in pair.with_clips
        }

    def _name(self, path: str) -> str:
        return Path(path).relative_to(self.folder).as_posix()

    def clear(self, **options) -> dict:
        progress = cleaning.Progress(self.list, options.pop("files", len(self.going())))
        cleaning.clear(self.list, [str(self.folder)], progress, **options)
        assert not progress.is_running
        return cleaning.overview(self.list)["last"]

    def on_disk(self) -> set[str]:
        return {self._name(str(p)) for p in self.folder.rglob("*.*") if p.is_file() and ".sqlite" not in p.name}


@pytest.fixture(autouse=True)
def bin_folder(tmp_path_factory, monkeypatch) -> Path:
    """Files that go are moved here, never to the Recycle Bin of this computer."""
    folder = tmp_path_factory.mktemp("bin")
    monkeypatch.setattr(delete_service, "send2trash", lambda path: shutil.move(path, folder))
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN))
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path_factory.mktemp("data")))
    return folder


@pytest.fixture
def make(tmp_path):
    return lambda copies, suggested=(): Shelf(tmp_path, copies, suggested)


# ------------------------------------------------------------------ which files


def test_a_scan_names_the_file_that_stays(tmp_path):
    _photo(tmp_path / "a.jpg", 1)
    shutil.copy(tmp_path / "a.jpg", tmp_path / "b.jpg")
    _photo(tmp_path / "other.jpg", 2, seconds=500)
    out = tmp_path / "list.sqlite"
    run_pipeline(
        ScanConfig(sources={"src": tmp_path}, output_path=out, auto_select_enabled=True,
                   auto_select_aggressive_delete=True),
        _CancelToken(), _SpyBus(),
    )
    found = cleaning.overview(str(out))
    assert [(pair["why"], {Path(pair[side]["path"]).name for side in ("copy", "stays")}) for pair in found["pairs"]] == [
        ("same_file", {"a.jpg", "b.jpg"})
    ]
    assert found["looked_at"] == 3
    assert found["scanned"]["folders"] == [str(tmp_path)]


def test_a_list_whose_scan_did_not_look_for_copies_offers_nothing(tmp_path):
    write_manifest([], tmp_path / "old.sqlite")
    assert cleaning.overview(str(tmp_path / "old.sqlite")) is None


def test_a_suggested_smaller_copy_is_offered_with_the_marked_ones(make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "small.jpg": ("a.jpg", SMALLER)}, suggested=("small.jpg",))
    assert shelf.going() == {"b.jpg": ("a.jpg", SAME_FILE), "small.jpg": ("a.jpg", SMALLER)}


def test_the_copy_of_a_smaller_copy_shows_the_file_that_really_stays(make):
    shelf = make({"c.jpg": ("b.jpg", SAME_FILE), "b.jpg": ("a.jpg", SMALLER)}, suggested=("b.jpg",))
    assert shelf.going() == {"c.jpg": ("a.jpg", SMALLER), "b.jpg": ("a.jpg", SMALLER)}


@pytest.mark.parametrize("change", [
    pytest.param(lambda s: set_decisions(s.list, {s.full("a.jpg"): "delete"}), id="the file that stays is marked"),
    pytest.param(lambda s: set_decisions(s.list, {s.full("b.jpg"): ""}), id="the user took the mark away"),
    pytest.param(lambda s: set_decisions(s.list, {s.full("b.jpg"): "ignore"}), id="the user skips it"),
    pytest.param(lambda s: set_locks(s.list, {s.full("b.jpg"): True}), id="the user locked it"),
])
def test_what_the_user_said_in_the_full_view_stands(make, change):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    change(shelf)
    assert shelf.going() == {}


def test_a_file_the_user_marked_by_hand_is_only_counted(make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    shelf.copies = shelf.copies[:1]
    shelf.write({shelf.full("b.jpg"), shelf.full("c.jpg")})
    assert set(shelf.going()) == {"b.jpg"}
    assert cleaning.overview(shelf.list)["other_marks"] == 1
    shelf.clear()
    assert shelf.on_disk() == {"a.jpg", "c.jpg"}


def test_two_files_that_name_each_other_both_stay(make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "a.jpg": ("b.jpg", SAME_FILE)})
    assert shelf.going() == {}


def test_copies_of_kept_prefers_the_same_bytes_and_a_file_that_stays():
    def row(name: str, hash_: str, **more) -> ManifestRow:
        return ManifestRow(name, "s", "EXACT", hash_, None, None, None, "", group_id="g", score=0.5, **more)

    rows = [
        row("going", "x"), row("best", "y"), row("same bytes", "x"),
        row("small", "z", copy_of="best"),
    ]
    rows[3].reason = SMALLER_COPY_REASON
    assert copies_of_kept(rows, {"going"}) == [
        Copy("going", "same bytes", SAME_FILE), Copy("small", "best", SMALLER, is_marked=False),
    ]


# --------------------------------------------------------------- keep this one too


def test_keep_too_stays_after_a_new_scan_and_can_be_taken_back(make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_PHOTO)})
    cleaning.keep_too(shelf.list, shelf.full("b.jpg"), True)
    assert set(shelf.going()) == {"c.jpg"}
    shelf.write({shelf.full("b.jpg"), shelf.full("c.jpg")})  # what a new scan does
    assert set(shelf.going()) == {"c.jpg"}
    assert [pair["kept"] for pair in cleaning.overview(shelf.list)["pairs"]] == [True, False]
    cleaning.keep_too(shelf.list, shelf.full("b.jpg"), False)
    assert set(shelf.going()) == {"b.jpg", "c.jpg"}


def test_a_clip_is_kept_and_goes_with_its_photo(make):
    live = {"two/live.jpg": ("one/live.jpg", SAME_FILE), "two/live.mov": ("one/live.mov", SAME_FILE)}
    shelf = make(live)
    assert len(cleaning.overview(shelf.list)["pairs"]) == 1
    cleaning.keep_too(shelf.list, shelf.full("two/live.jpg"), True)
    assert shelf.going() == {}
    cleaning.keep_too(shelf.list, shelf.full("two/live.jpg"), False)
    assert shelf.clear()["files"] == 2
    assert shelf.on_disk() == {"one/live.jpg", "one/live.mov"}


# ------------------------------------------------------------------------ clearing


def test_clearing_moves_the_copies_to_the_bin(make, bin_folder):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "small.jpg": ("a.jpg", SMALLER)}, suggested=("small.jpg",))
    last = shelf.clear()
    assert shelf.on_disk() == {"a.jpg"}
    assert {p.name for p in bin_folder.iterdir()} == {"b.jpg", "small.jpg"}
    assert (last["files"], last["bytes"], last["left"]) == (2, 140, {})
    assert shelf.going() == {}


def _delete(name):
    return lambda shelf: os.remove(shelf.full(name))


def _edit(name):
    return lambda shelf: Path(shelf.full(name)).write_bytes(b"edited since")


def _make_one_file(shelf):
    os.remove(shelf.full("b.jpg"))
    os.link(shelf.full("a.jpg"), shelf.full("b.jpg"))


@pytest.mark.parametrize("change, reason", [
    pytest.param(_delete("a.jpg"), "staying_file_gone", id="the file that stays was deleted"),
    pytest.param(_edit("a.jpg"), "staying_file_gone", id="the file that stays was edited"),
    pytest.param(_make_one_file, "staying_file_gone", id="both names are one file"),
    pytest.param(_edit("b.jpg"), "file_changed", id="the copy was edited"),
    pytest.param(_delete("b.jpg"), "already_gone", id="the copy is gone"),
])
def test_nothing_goes_when_the_copy_is_not_one_any_more(make, bin_folder, change, reason):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    change(shelf)
    before = shelf.on_disk()
    assert shelf.clear()["left"] == {reason: 1}
    assert (shelf.on_disk(), list(bin_folder.iterdir())) == (before, [])
    assert shelf.going() == {}, "it is not offered again before a new scan"


def test_a_file_in_use_can_be_tried_again(make, monkeypatch):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    works = delete_service.send2trash

    def in_use(path):
        raise PermissionError(13, "in use", path)

    monkeypatch.setattr(delete_service, "send2trash", in_use)
    assert shelf.clear()["left"] == {"not_allowed": 1}
    monkeypatch.setattr(delete_service, "send2trash", works)
    assert shelf.clear()["files"] == 1


def test_stop_leaves_the_rest_and_going_on_adds_up(make):
    shelf = make({f"{n}.jpg": ("a.jpg", SAME_FILE) for n in range(4)})
    progress = cleaning.Progress(shelf.list, 4)

    def look(pair):
        if progress.done == 1:
            progress.stop.set()
        return None

    cleaning.clear(shelf.list, [str(shelf.folder)], progress, look=look)
    last = cleaning.overview(shelf.list)["last"]
    assert (last["files"], last["left"]) == (2, {"stopped": 2})
    last = shelf.clear()
    assert last["files"] == 2
    assert [place["bytes"] for place in last["places"].values()] == [4 * 50]


def test_nothing_goes_when_the_list_changed_since_the_question(make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear(files=2)
    assert shelf.on_disk() == {"a.jpg", "b.jpg"}


def test_what_cannot_come_back_goes_last_or_not_at_all(make, monkeypatch):
    copies = {f"{drive}{n}.jpg": ("a.jpg", SAME_FILE) for n in range(2) for drive in "XY"}
    shelf = make(copies)
    monkeypatch.setattr(cleaning, "drive_of", lambda path: Path(path).name[0])
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE if drive == "X" else NAS_BIN))
    order = []

    def look(pair):
        order.append(Path(pair.copy.file_path).name)
        return "not now"

    shelf.clear(look=look)
    assert [name[0] for name in order] == ["Y", "Y", "X", "X"]
    last = shelf.clear(files=2, leave_drives=["X"])
    assert last["left_drives"] == {"X": 2}
    assert shelf.on_disk() == {"a.jpg", "X0.jpg", "X1.jpg"}


# ---------------------------------------------------------------------- the routes


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(frontend_dist=tmp_path / "none"), base_url="http://127.0.0.1") as client:
        yield client


def _until_done(client) -> dict:
    for _ in range(200):
        progress = client.get("/api/cleaning/progress").json()
        if not progress["running"]:
            return progress
        time.sleep(0.02)
    raise AssertionError("the clearing does not end")


def test_the_way_through_the_routes(client, make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    assert client.get("/api/cleaning").json() == {"found": None}, "no list of its own yet"
    refused = client.post("/api/cleaning/clear", json={"list_path": shelf.list, "files": 2})
    assert refused.status_code == 403, "a list nobody opened"
    found = client.get("/api/cleaning", params={"list_path": shelf.list}).json()["found"]
    assert len(found["pairs"]) == 2
    keep = {"list_path": shelf.list, "path": shelf.full("b.jpg"), "keep": True}
    assert client.post("/api/cleaning/keep", json=keep).status_code == 200
    assert client.post("/api/cleaning/keep", json={**keep, "path": "nothing"}).status_code == 404
    assert client.post("/api/cleaning/clear", json={"list_path": shelf.list, "files": 1}).status_code == 202
    assert _until_done(client) == {"running": False, "total": 1, "done": 1, "bytes": 50, "error": None}
    assert shelf.on_disk() == {"a.jpg", "b.jpg"}


def test_a_clearing_that_cannot_start_says_so(client, make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    client.get("/api/cleaning", params={"list_path": shelf.list})
    client.post("/api/cleaning/clear", json={"list_path": shelf.list, "files": 7})
    assert _until_done(client)["error"] == "list_changed"
    client.app.state.execute_lock._locked = True
    assert client.post("/api/cleaning/clear", json={"list_path": shelf.list, "files": 1}).status_code == 409


def test_the_places_exist(client):
    places = client.get("/api/cleaning/places").json()
    assert places["list_path"].endswith("cleaning.sqlite")
    assert places["drives"]
    assert all(os.path.isdir(one["path"]) for one in [*places["folders"], *places["drives"]])


@pytest.mark.parametrize(
    "is_fixed, settings, expected",
    [
        (True, {"NukeOnDelete": 0, "MaxCapacity": 51_200}, DriveBin(BIN, 50 * 1024**3)),
        (True, {}, DriveBin(BIN)),  # nothing was ever deleted there
        (True, {"NukeOnDelete": 1, "MaxCapacity": 51_200}, DriveBin(GONE)),
        (True, None, DriveBin(GONE)),
        (False, {"NukeOnDelete": 0, "MaxCapacity": 51_200}, DriveBin(GONE)),
    ],
    ids=["bin", "new disk", "user turned the bin off", "disk unknown to Windows", "stick or network"],
)
def test_the_bin_is_promised_only_where_windows_keeps_one(monkeypatch, is_fixed, settings, expected):
    monkeypatch.setattr(deleted_places.sys, "platform", "win32")
    monkeypatch.setattr(deleted_places, "is_fixed", lambda drive: is_fixed)
    monkeypatch.setattr(deleted_places, "_bin_settings", lambda drive: settings)
    assert drive_bin("Q:") == expected


def test_a_share_with_a_recycle_folder_keeps_what_is_deleted(monkeypatch, tmp_path):
    monkeypatch.setattr(deleted_places.sys, "platform", "win32")
    monkeypatch.setattr(deleted_places, "is_fixed", lambda drive: False)
    monkeypatch.setattr(deleted_places.os.path, "isdir", lambda path: path == "Q:\\#recycle")
    assert drive_bin("Q:") == DriveBin(NAS_BIN)
    assert drive_bin("R:") == DriveBin(GONE)


@pytest.mark.skipif(os.name != "nt", reason="asks Windows itself; elsewhere there is nobody to ask")
def test_windows_knows_the_bin_of_its_own_disk():
    """The names and types of the calls: a wrong one says that no disk has a bin."""
    drive = os.environ["SystemDrive"]
    assert deleted_places.is_fixed(drive)
    assert deleted_places._bin_settings(drive) is not None


def test_a_drive_that_does_not_answer_keeps_nobody_waiting(monkeypatch):
    """A NAS that is switched off. It then counts as a drive without a bin, so the user has to agree."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.2)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: time.sleep(5) if drive == "J:" else DriveBin(BIN))
    started = time.monotonic()
    assert deleted_places.drive_bins(["D:", "J:"]) == {"D:": DriveBin(BIN), "J:": DriveBin(GONE)}
    assert time.monotonic() - started < 3
