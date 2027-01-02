"""The simple way through the app: only a proven copy goes, and only while the other file is there."""

from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.web.main import create_app
from core.app_service import bin_room, cleaning, path_safety
from core.app_service.cancel_token import _CancelToken
from core.app_service.dtos import ScanConfig
from core.app_service.execute_service import execute_decisions
from core.app_service.review_service import load_review, set_decisions, set_locks
from core.app_service.scan_runner import run_pipeline
from core.services.auto_select import SMALLER_COPY_REASON, copies_of_kept
from infrastructure import copies_facts, delete_service, deleted_places, list_file
from infrastructure.copies_facts import SAME_FILE, SAME_PHOTO, SMALLER, Copy
from infrastructure.deleted_places import AWAY, BIN, GONE, NAS_BIN, DriveBin, bin_used, drive_bin
from infrastructure.library import Library, SeenFile
from infrastructure.manifest_repository import DeleteSession, ManifestRepository
from infrastructure.to_bin import GoneForGood, NoBinForIt
from scanner.dedup import ManifestRow
from scanner.manifest import write_manifest
from tests.test_execute_places import link, looks_at, when
from tests.test_jpeg_live_identity import CID, _apple_note, _cid_entry
from tests.test_movie_digest import MEDIA, _box, _movie, _packet
from tests.test_other_shot import _photo
from tests.test_picture_digest import XMP_HEAD, _segment
from tests.test_scan_runner import _SpyBus
from tests.test_written import _data, _keys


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
        file = self.folder / name
        return ManifestRow(
            source_path=str(file), source_label="s", action="EXACT" if is_copy else "",
            source_hash=hashlib.sha256(file.read_bytes()).hexdigest(),
            mtime=when(file), creation_date=when(file),
            phash=None, hamming_distance=None, duplicate_of=None, reason="", group_id="g",
            file_size_bytes=file.stat().st_size, score=0.5 if is_copy else 0.9,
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

    def clear(self, *names: str, files: int | None = None, for_good=(), away=(), look=None, progress=None) -> dict:
        """The user agrees to ``names``, or to all that is offered."""
        shown = [self._name(pair["copy"]["path"]) for pair in cleaning.overview(self.list)["pairs"] if not pair["kept"]]
        progress = progress or cleaning.Progress(self.list, 0)
        progress.total = files if files is not None else len(names or self.going())
        more = {"look": look} if look else {}
        try:
            cleaning.clear(
                self.list, [str(self.folder)], progress, [self.full(name) for name in names or shown], for_good, away, **more
            )
        finally:
            assert not progress.is_running
        return cleaning.overview(self.list)["last"]

    def marks(self) -> dict[str, str]:
        with sqlite3.connect(self.list) as conn:
            rows = conn.execute("SELECT source_path, user_decision FROM migration_manifest WHERE outcome = ''")
            return {self._name(path): decision or "" for path, decision in rows}

    def execute(self) -> None:
        """What the button of the full window does."""
        execute_decisions(self.list, allowed_roots=[str(self.folder)])

    def on_disk(self) -> set[str]:
        """Each file once, by where it really is: on Windows, rglob also goes through a junction."""
        files = [p.resolve() for p in self.folder.rglob("*.*") if p.is_file() and ".sqlite" not in p.name]
        return {file.relative_to(self.folder.resolve()).as_posix() for file in files}


@pytest.fixture(autouse=True)
def bin_folder(tmp_path_factory, monkeypatch) -> Path:
    """Files that go are moved here, never to the Recycle Bin of this computer."""
    folder = tmp_path_factory.mktemp("bin")
    monkeypatch.setattr(delete_service, "send2trash", lambda path, *agreed: shutil.move(path, folder))
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN))
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: sum(p.stat().st_size for p in folder.iterdir()))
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


def _simple_scan(folder: Path, **options) -> str:
    out = folder / "list.sqlite"
    run_pipeline(
        ScanConfig(sources={"src": folder}, output_path=out,
                   **{"auto_select_enabled": True, "auto_select_aggressive_delete": True, **options}),
        _CancelToken(), _SpyBus(),
    )
    return str(out)


def _live_photo(folder: Path, clip: bytes | None, *, by_name: bool = False, stars: bool = False) -> None:
    """A photo that is equal in every folder, and its Live video."""
    folder.mkdir()
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif[0x8769] = {0x9003: "2024:06:12 20:38:00"} | ({} if by_name else {0x927C: _apple_note([_cid_entry()])})
    picture = Image.effect_mandelbrot((640, 480), (-2.0, -1.2, 0.8, 1.2), 60).convert("RGB")
    picture.save(folder / "IMG_1.jpg", "JPEG", quality=95, exif=exif.tobytes())
    if stars:
        data = (folder / "IMG_1.jpg").read_bytes()
        text = _segment(0xE1, XMP_HEAD + _packet('xmp:Rating="5"'))
        (folder / "IMG_1.jpg").write_bytes(data[:2] + text + data[2:])
    if clip is not None:
        (folder / "IMG_1.mov").write_bytes(clip)


def _clip(title: str = "", media: bytes = MEDIA, *, by_name: bool = False) -> bytes:
    notes = [] if by_name else [("com.apple.quicktime.content.identifier", _data(CID))]
    if title:
        notes.append(("com.apple.quicktime.title", _data(title)))
    return _movie(media, more=_box(b"meta", _keys(*notes)) if notes else b"")


@pytest.mark.parametrize("auto_select", [True, False], ids=["auto-select on", "auto-select off"])
@pytest.mark.parametrize(("first", "second", "goes"), [
    pytest.param({"clip": _clip()}, {"clip": _clip()}, {"b/IMG_1.jpg", "b/IMG_1.mov"}, id="the same clip"),
    pytest.param({"clip": _clip()}, {"clip": _clip(media=MEDIA + b"more of it")}, set(), id="a longer clip"),
    pytest.param({"clip": None}, {"clip": _clip()}, {"a/IMG_1.jpg"}, id="one photo has no clip"),
    pytest.param({"clip": None, "stars": True}, {"clip": _clip()}, set(), id="one has the stars, one the clip"),
    pytest.param(
        {"clip": None, "by_name": True}, {"clip": _clip(by_name=True), "by_name": True}, {"a/IMG_1.jpg"},
        id="one photo has no clip, paired by the name"),
    pytest.param(
        {"clip": _clip(by_name=True), "by_name": True}, {"clip": _clip(by_name=True), "by_name": True, "stars": True},
        {"a/IMG_1.jpg"}, id="the stars and the clip that ranks first are in two folders, paired by the name"),
])
def test_a_live_photo_goes_only_when_its_clip_stays_too(tmp_path, first, second, goes, auto_select):
    """Catches: the photo is a byte copy, so it goes, and the only copy of its clip goes
    with it, or a photo that stays loses its clip to a copy in another folder."""
    _live_photo(tmp_path / "a", **first)
    _live_photo(tmp_path / "b", **second)
    out = _simple_scan(tmp_path, auto_select_enabled=auto_select)
    groups = load_review(out)["groups"]
    rows = {Path(item["file_path"]).relative_to(tmp_path).as_posix(): item for group in groups for item in group["items"]}
    marked = {name for name, item in rows.items() if item["user_decision"] == "delete"}
    offered = {
        Path(one.copy.file_path).relative_to(tmp_path).as_posix()
        for pair in (cleaning.find(out) or ([],))[0] for one in pair.with_clips
    }
    assert marked == offered == (goes if auto_select else set())
    # "Keep best" offers nothing else; it never offers what the scan calls an original.
    assert {name for name, item in rows.items() if item["suggestion"] == "delete"} <= goes
    if not goes:
        assert all(group["question"] for group in groups), "the user is asked to look"


@pytest.mark.parametrize("has_exiftool", [True, False], ids=["as installed", "without exiftool"])
@pytest.mark.parametrize("titled", ["a", "b"])
def test_a_clip_with_a_title_of_its_own_stays_with_its_photo(tmp_path, monkeypatch, titled, has_exiftool):
    """Catches: the photos are equal, so one goes and takes the only clip with the title.
    Without exiftool the notes of a clip are not read, and then both pairs stay."""
    if not has_exiftool:
        def missing(*_args, **_kwargs):
            raise FileNotFoundError("exiftool not found")

        monkeypatch.setattr("scanner.exif.ExiftoolProcess", missing)
    for folder in ("a", "b"):
        _live_photo(tmp_path / folder, _clip("first steps" if folder == titled else ""))
    for auto_select in (True, False):
        items = [item for group in load_review(_simple_scan(tmp_path, auto_select_enabled=auto_select))["groups"] for item in group["items"]]
        going = {item["file_path"] for item in items if "delete" in (item["user_decision"], item["suggestion"])}
        assert not {path for path in going if Path(path).parent.name == titled}


def test_a_copy_stays_when_the_user_has_deleted_the_file_that_proved_it(tmp_path, bin_folder):
    """Two equal files hold the stars, the best file does not. One of the two proves the
    other, and the user deletes that one himself between the scan and the clearing."""
    for name, text in (("a.jpg", 'photoshop:Headline="a day out"'), ("b.jpg", 'xmp:Rating="5"')):
        _photo(tmp_path / name, 1)
        data = (tmp_path / name).read_bytes()
        (tmp_path / name).write_bytes(data[:2] + _segment(0xE1, XMP_HEAD + _packet(text)) + data[2:])
    shutil.copy(tmp_path / "b.jpg", tmp_path / "c.jpg")
    out = _simple_scan(tmp_path)
    ((pair,), _) = cleaning.find(out)
    copy, proof = Path(pair.copy.file_path), Path(pair.stays.file_path)
    assert {copy.name, proof.name} == {"b.jpg", "c.jpg"}
    proof.unlink()
    cleaning.clear(out, [str(tmp_path)], cleaning.Progress(out, 1), [str(copy)], ())
    assert cleaning.overview(out)["last"]["left"] == {"staying_file_gone": 1}
    assert copy.exists() and not list(bin_folder.iterdir())
    assert cleaning.find(out)[0] == []


def test_a_list_whose_scan_did_not_look_for_copies_offers_nothing(tmp_path):
    write_manifest([], tmp_path / "old.sqlite")
    assert cleaning.overview(str(tmp_path / "old.sqlite")) is None


def test_the_numbers_of_a_large_list_take_no_longer_than_finding_its_pairs(tmp_path):
    """Catches: with 12,000 copies the page came after 13 seconds instead of 1.3, because a step
    for each file went through all copies."""
    names = [(str(tmp_path / f"{at}.jpg"), str(tmp_path / f"{at} (1).jpg")) for at in range(10_000)]
    rows = [
        ManifestRow(source_path=path, source_label="s", action="EXACT" if path == copy else "", source_hash=stays,
                    phash=None, hamming_distance=None, duplicate_of=None, reason="", group_id=stays,
                    file_size_bytes=1, score=0.5)
        for stays, copy in names for path in (stays, copy)
    ]
    out = tmp_path / "list.sqlite"
    write_manifest(rows, out, keepers=set(), non_keepers_for_delete={copy for _, copy in names},
                   copies=[Copy(copy, stays, SAME_FILE) for stays, copy in names], folders=[str(tmp_path)])

    def seconds(read) -> float:
        started = time.perf_counter()
        read(str(out))
        return time.perf_counter() - started

    assert len(cleaning.overview(str(out))["pairs"]) == 10_000
    # In turns and more than once: other work on the machine must not hit only one of them.
    took = [(seconds(cleaning.overview), seconds(cleaning.find)) for _ in range(5)]
    # 2.5 times as long, and 3.5 while the coverage is measured; with one such step more than 40.
    assert min(one for one, _ in took) < 10 * min(other for _, other in took), took


def test_a_list_from_a_scan_that_asked_for_less_proof_needs_a_new_search(tmp_path, monkeypatch):
    """Catches: a copy with 5 stars of its own went, because the list was written before ratings
    counted."""
    _photo(tmp_path / "a.jpg", 1)
    shutil.copy(tmp_path / "a.jpg", tmp_path / "b.jpg")
    with monkeypatch.context() as earlier:
        earlier.setattr(copies_facts, "PROOF", None)
        out = _simple_scan(tmp_path)
    assert cleaning.overview(out) is None
    with pytest.raises(ValueError, match="list_changed"):
        cleaning.clear(out, [str(tmp_path)], cleaning.Progress(out, 1), [str(tmp_path / "b.jpg")], ())
    assert {path.name for path in tmp_path.glob("*.jpg")} == {"a.jpg", "b.jpg"}
    assert len(cleaning.find(_simple_scan(tmp_path))[0]) == 1


def _as_of_version(list_path: str, proof: int | None) -> None:
    """The list as the version with this proof wrote it down; the first one had no number."""
    scanned = copies_facts.read_scanned(list_path)
    with sqlite3.connect(list_path) as conn:
        copies_facts.write_value(conn, "scanned", json.dumps({**scanned, "proof": proof}))


@pytest.mark.parametrize("earlier", [None, copies_facts.PROOF - 1])
def test_a_list_of_an_older_version_says_where_it_looked_and_what_was_cleared(client, make, monkeypatch, earlier):
    """Catches: after an update the page asked where to look as if there had never been a search,
    and nobody said what became of a clearing that was cut off."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 10_000))
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    shelf.clear("b.jpg")
    cut_off = {"going": {shelf.full("b.jpg"): 50, shelf.full("c.jpg"): 50}, "left": {}}
    copies_facts.write_cleared(shelf.list, copies_facts.read_cleared(shelf.list) | cut_off)
    _as_of_version(shelf.list, earlier)
    found, first = (
        client.get("/api/cleaning", params={"list_path": shelf.list, "part": part}).json()["found"]
        for part in ("question", "first")
    )
    assert first == found and found["rest"] is None, "nothing follows that the page would wait for"
    assert found["is_older"] is True
    assert found["unreadable"] is None, "it must not say 0"
    assert (found["scanned"]["folders"], found["looked_at"]) == ([str(shelf.folder)], 3)
    assert (found["last"]["files"], found["last"]["left"], found["last"]["interrupted"]) == (1, {"interrupted": 1}, True)
    assert found["pairs"] == [], "nothing that an older version called a copy is offered"
    _simple_scan(shelf.folder)
    now = client.get("/api/cleaning", params={"list_path": str(shelf.folder / "list.sqlite")}).json()["found"]
    assert "is_older" not in now


def test_a_scan_that_looked_for_no_copies_is_no_result_of_an_older_version(client, tmp_path):
    _photo(tmp_path / "a.jpg", 1)
    out = _simple_scan(tmp_path, auto_select_aggressive_delete=False)
    list(ManifestRepository().load(out))  # as the full window reads it
    assert client.get("/api/cleaning", params={"list_path": out}).json() == {"found": None}


def test_a_list_of_a_newer_version_offers_nothing_and_is_not_called_older(client, make):
    """Catches: after going back to an earlier version, the page said that the app now checks
    more strictly than the version that made the list."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    _as_of_version(shelf.list, copies_facts.PROOF + 1)
    assert client.get("/api/cleaning", params={"list_path": shelf.list}).json() == {"found": None}


def test_a_scan_without_delete_marks_did_not_look_for_copies(tmp_path):
    _photo(tmp_path / "a.jpg", 1)
    shutil.copy(tmp_path / "a.jpg", tmp_path / "b.jpg")
    out = tmp_path / "list.sqlite"
    run_pipeline(ScanConfig(sources={"src": tmp_path}, output_path=out), _CancelToken(), _SpyBus())
    assert cleaning.overview(str(out)) is None


@pytest.mark.parametrize("why", [SMALLER, SAME_PHOTO], ids=["a smaller version", "every pixel is equal"])
def test_a_copy_that_is_not_proven_stays_and_is_named(make, why):
    """Catches: a photo with a small difference goes, and nobody was asked about it."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "seems.jpg": ("a.jpg", why)}, suggested=("seems.jpg",))
    assert shelf.going() == {"b.jpg": ("a.jpg", SAME_FILE)}
    result = cleaning.overview(shelf.list)
    assert (result["not_proven"], result["alike"], result["unsure"]) == (1, 0, 0)
    set_decisions(shelf.list, {shelf.full("seems.jpg"): "delete"})  # "Keep best" in the full window
    assert shelf.going() == {"b.jpg": ("a.jpg", SAME_FILE)}
    result = cleaning.overview(shelf.list)
    assert (result["not_proven"], result["alike"], result["other_marks"]) == (0, 0, 1)
    shelf.clear()
    assert shelf.on_disk() == {"a.jpg", "seems.jpg"}


def test_a_copy_goes_only_for_a_file_that_is_proven_to_be_the_same(make):
    """``b`` only seems to be ``a``. So ``c`` may go for ``b`` while that stays, never for ``a``."""
    shelf = make({"c.jpg": ("b.jpg", SAME_FILE), "b.jpg": ("a.jpg", SMALLER)}, suggested=("b.jpg",))
    assert shelf.going() == {"c.jpg": ("b.jpg", SAME_FILE)}
    set_decisions(shelf.list, {shelf.full("b.jpg"): "delete"})
    assert shelf.going() == {}


def test_the_copy_of_a_copy_shows_the_file_that_really_stays(make):
    shelf = make({"c.jpg": ("b.jpg", SAME_FILE), "b.jpg": ("a.jpg", SAME_PHOTO)})
    assert shelf.going() == {"c.jpg": ("a.jpg", SAME_PHOTO), "b.jpg": ("a.jpg", SAME_PHOTO)}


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
        row("small", "z", copy_of="best"), row("equals none", "q"),
    ]
    rows[3].reason = SMALLER_COPY_REASON
    assert copies_of_kept(rows, {"going", "equals none"}) == [
        Copy("going", "same bytes", SAME_FILE), Copy("small", "best", SMALLER, is_marked=False),
    ]


# --------------------------------------------------------------- keep this one too


def test_keep_too_stays_after_a_new_scan_and_can_be_taken_back(make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_PHOTO)})
    cleaning.keep_too(shelf.list, shelf.full("b.jpg"), True)
    assert set(shelf.going()) == {"c.jpg"}
    shelf.write({shelf.full("b.jpg"), shelf.full("c.jpg")})  # what a new scan does
    assert set(shelf.going()) == {"c.jpg"}
    assert shelf.marks()["b.jpg"] == "", "Execute in the full window leaves it as well"
    assert [pair["kept"] for pair in cleaning.overview(shelf.list)["pairs"]] == [True, False]
    cleaning.keep_too(shelf.list, shelf.full("b.jpg"), False)
    assert set(shelf.going()) == {"b.jpg", "c.jpg"}


def test_a_scan_waits_for_what_the_user_kept_rather_than_forget_it(make, monkeypatch):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})

    def in_use(path):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(copies_facts, "open_to_read", in_use)
    with pytest.raises(sqlite3.OperationalError):
        shelf.write({shelf.full("b.jpg")})


def test_a_clip_is_kept_and_goes_with_its_photo(make):
    live = {"two/live.jpg": ("one/live.jpg", SAME_FILE), "two/live.mov": ("one/live.mov", SAME_FILE)}
    shelf = make(live)
    assert len(cleaning.overview(shelf.list)["pairs"]) == 1
    cleaning.keep_too(shelf.list, shelf.full("two/live.jpg"), True)
    assert shelf.going() == {}
    cleaning.keep_too(shelf.list, shelf.full("two/live.jpg"), False)
    assert shelf.clear()["files"] == 2
    assert shelf.on_disk() == {"one/live.jpg", "one/live.mov"}


LIVE = {"two/live.jpg": ("one/live.jpg", SAME_FILE), "two/live.mov": ("one/live.mov", SAME_FILE)}


def test_a_clip_stays_while_its_photo_stays(make):
    shelf = make(LIVE)
    set_locks(shelf.list, {shelf.full("two/live.jpg"): True})
    assert shelf.going() == {}


def test_a_clip_stays_with_a_photo_that_was_refused(make):
    shelf = make(LIVE)
    os.remove(shelf.full("one/live.jpg"))
    shelf.clear()
    assert shelf.going() == {}
    shelf.execute()
    assert shelf.on_disk() == {"one/live.mov", "two/live.jpg", "two/live.mov"}


def test_a_clip_of_two_photos_stays_with_the_one_that_was_kept(make):
    shelf = make({**LIVE, "two/live 2.jpg": ("one/live.jpg", SAME_PHOTO)})
    cleaning.keep_too(shelf.list, shelf.full("two/live 2.jpg"), True)
    assert set(shelf.going()) == {"two/live.jpg"}


def test_a_file_too_large_for_the_bin_is_not_offered(make, monkeypatch):
    """Windows deletes it for good at once, whatever the bin of the drive is."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 60))
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "large file.jpg": ("a.jpg", SAME_FILE)})
    assert [Path(pair["copy"]["path"]).name for pair in cleaning.overview(shelf.list)["pairs"]] == ["b.jpg"]
    last = shelf.clear("b.jpg")
    assert shelf.on_disk() == {"a.jpg", "large file.jpg"}
    assert [place["size"] for place in last["places"].values()] == [60], "the page at the end says what it holds"


def test_what_is_too_large_for_the_bin_is_counted_once_and_with_its_clips(make, monkeypatch):
    """Catches: these copies were in no sentence of the page, or in one about something else
    ("marked for delete in All tools", "look alike")."""
    shelf = make({
        **LIVE, "b.jpg": ("a.jpg", SAME_FILE), "large file.jpg": ("a.jpg", SAME_FILE),
        "another large file.jpg": ("a.jpg", SAME_FILE),
    })
    cleaning.keep_too(shelf.list, shelf.full("large file.jpg"), True)

    def numbers(size: int) -> tuple[int, int, dict[str, int]]:
        monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, size))
        result = cleaning.overview(shelf.list)
        others = {name: result[name] for name in ("alike", "unsure", "not_proven", "other_marks")}
        return sum(1 + len(pair["clips"]) for pair in result["pairs"]), result["too_large"], others

    offered, too_large, others = numbers(10_000)
    assert (offered, too_large, others["other_marks"]) == (5, 0, 0)
    # Two photos, and a Live Photo, which is two files.
    assert numbers(130) == (1, 4, others)


# ------------------------------------------------------------------------ clearing


@pytest.mark.parametrize("missed", [set(), {"S:"}], ids=["", "its bin missed a file"])
@pytest.mark.parametrize("now", [DriveBin(BIN, 10_000), DriveBin(BIN), DriveBin(GONE), DriveBin(AWAY)], ids=str)
def test_what_stays_on_a_drive_that_did_not_answer_says_so(make, monkeypatch, now, missed):
    """Catches: a disk is slow while the user is asked and answers a moment later, and the last
    page sends the user to empty its Recycle Bin, or says nothing of the files."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "slow/b.jpg": ("slow/a.jpg", SAME_FILE)})
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: "S:" if "slow" in Path(path).parts else "D:")
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: now if drive == "S:" else DriveBin(BIN, 10_000))
    monkeypatch.setattr(deleted_places, "_have_missed", missed)
    last = shelf.clear("b.jpg", away=["S:"])
    assert (last["files"], last["left"], last["left_drives"]) == (1, {"away": 1}, {})


def test_a_disk_that_answers_late_and_does_not_say_how_full_its_bin_is_ends_nothing_early(make, monkeypatch):
    """Catches: the files went, and the page ends with an error in place of the result."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "slow/b.jpg": ("slow/a.jpg", SAME_FILE)})
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: "S:" if "slow" in Path(path).parts else "D:")
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 10_000))
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: None if drive == "S:" else 0)
    last = shelf.clear("b.jpg", away=["S:"])
    assert (last["files"], last["left"]) == (1, {"away": 1})


def test_nothing_goes_on_a_disk_that_does_not_say_whether_it_has_a_bin(make, monkeypatch):
    """Catches: a disk that is slow for a moment counts as one without a bin, and after a tick its
    files are deleted for good."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    awake = threading.Event()
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: awake.wait() and DriveBin(BIN))
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.05)
    try:
        with pytest.raises(ValueError, match="list_changed"):
            shelf.clear("b.jpg", for_good=[deleted_places.drive_of(shelf.full("b.jpg"))])
    finally:
        awake.set()
    assert shelf.on_disk() == {"a.jpg", "b.jpg"}


def test_clearing_moves_the_copies_to_the_bin(make, bin_folder):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_PHOTO)})
    last = shelf.clear()
    assert shelf.on_disk() == {"a.jpg"}
    assert {p.name for p in bin_folder.iterdir()} == {"b.jpg", "c.jpg"}
    assert (last["files"], last["bytes"], last["left"]) == (2, 100, {})
    assert shelf.going() == {}


def _delete(name):
    return lambda shelf: os.remove(shelf.full(name))


def _edit(name):
    return lambda shelf: Path(shelf.full(name)).write_bytes(b"edited since")


def _edit_same_size(name):
    """An uncompressed TIFF keeps its size when it is edited."""
    def change(shelf):
        file = Path(shelf.full(name))
        file.write_bytes(b"X" * file.stat().st_size)
        os.utime(file, (1_900_000_000, 1_900_000_000))
    return change


def _make_one_file(shelf):
    os.remove(shelf.full("b.jpg"))
    os.link(shelf.full("a.jpg"), shelf.full("b.jpg"))


@pytest.mark.parametrize("change, reason", [
    pytest.param(_delete("a.jpg"), "staying_file_gone", id="the file that stays was deleted"),
    pytest.param(_edit("a.jpg"), "staying_file_gone", id="the file that stays was edited"),
    pytest.param(_edit_same_size("a.jpg"), "staying_file_gone", id="the file that stays was edited, same size"),
    pytest.param(_edit_same_size("b.jpg"), "file_changed", id="the copy was edited, same size"),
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
    shelf.execute()
    assert shelf.on_disk() == before, "no mark is left for the full window to act on"


def test_a_file_that_was_only_touched_still_goes(make):
    """A backup or a sync tool gave it a new date; the bytes are the same."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    os.utime(shelf.full("a.jpg"), (1_900_000_000, 1_900_000_000))
    assert shelf.clear()["files"] == 1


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

    last = shelf.clear(progress=progress, look=look)
    assert (last["files"], last["left"]) == (2, {"stopped": 2})
    last = shelf.clear()
    assert last["files"] == 2
    assert [place["bytes"] for place in last["places"].values()] == [4 * 50]


@pytest.mark.parametrize("names, files", [
    pytest.param(("b.jpg", "c.jpg"), 3, id="another number of files"),
    pytest.param(("b.jpg", "a.jpg"), 2, id="a file that is not offered"),
    pytest.param(("b.jpg",), 1, id="another file is offered by now"),
])
def test_nothing_goes_when_the_list_is_not_the_one_the_user_agreed_to(make, names, files):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear(*names, files=files)
    assert shelf.on_disk() == {"a.jpg", "b.jpg", "c.jpg"}


def test_a_drive_that_lost_its_bin_since_the_question_keeps_its_files(make, monkeypatch):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE))
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear()
    assert shelf.on_disk() == {"a.jpg", "b.jpg"}


def test_nothing_goes_outside_the_folders_of_the_list(make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    progress = cleaning.Progress(shelf.list, 1)
    cleaning.clear(shelf.list, [str(shelf.folder / "elsewhere")], progress, [shelf.full("b.jpg")])
    assert shelf.on_disk() == {"a.jpg", "b.jpg"}


def _keep_group(shelf, name):
    with sqlite3.connect(shelf.list) as conn:
        conn.execute("UPDATE migration_manifest SET group_handled = 1, user_decision = ''")


@pytest.mark.parametrize("say", [
    pytest.param(lambda s, name: set_decisions(s.list, {s.full(name): "ignore"}), id="skip"),
    pytest.param(lambda s, name: set_locks(s.list, {s.full(name): True}), id="lock"),
    pytest.param(lambda s, name: set_decisions(s.list, {s.full("a.jpg"): "delete"}), id="the other one goes"),
    pytest.param(_keep_group, id="keep all"),
])
@pytest.mark.parametrize("has_two_rounds", [False, True])
def test_what_the_user_says_during_the_clearing_counts(make, monkeypatch, say, has_two_rounds):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "y.jpg": ("a.jpg", SAME_PHOTO)})
    if has_two_rounds:
        monkeypatch.setattr(deleted_places, "drive_of", lambda path: Path(path).name[0])
        monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE if drive == "y" else BIN))

    def look(pair):
        if pair.copy.file_path.endswith("b.jpg"):
            say(shelf, "y.jpg")
        return None

    last = shelf.clear(look=look, for_good=["y"])
    assert "y.jpg" in shelf.on_disk()
    # "Keep all" is about the group, so also about b.jpg, which had its turn just then.
    both = say is _keep_group
    assert (last["files"], last["left"]) == ((0, {"decided": 2}) if both else (1, {"decided": 1}))


@pytest.mark.parametrize("say", [
    pytest.param(lambda s: set_locks(s.list, {s.full("two/live.jpg"): True}), id="the photo is locked"),
    pytest.param(lambda s: set_decisions(s.list, {s.full("one/live.jpg"): "delete"}), id="the photo that stays is marked"),
])
def test_a_clip_stays_with_a_photo_decided_before_its_round(make, monkeypatch, say):
    """Catches: half of a Live Photo that the user has just locked is gone for good."""
    shelf = make({
        "one.jpg": ("a.jpg", SAME_FILE), "two/live.jpg": ("one/live.jpg", SAME_FILE), "two/live.mov": ("one/live.mov", SAME_FILE),
    })
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: "S:" if "two" in Path(path).parts else "D:")
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE if drive == "S:" else BIN))
    last = shelf.clear(for_good=["S:"], look=lambda pair: say(shelf) and None)
    assert {"two/live.jpg", "two/live.mov"} <= shelf.on_disk()
    assert (last["files"], last["left"]) == (1, {"decided": 2})


def test_a_clip_that_stays_with_its_photo_is_counted_for_the_same_reason(make):
    """Catches: the page says that Windows does not allow it, though the user locked the photo."""
    shelf = make({
        "a1.jpg": ("a.jpg", SAME_FILE), "two/live.jpg": ("one/live.jpg", SAME_FILE), "two/live.mov": ("one/live.mov", SAME_FILE),
    })
    last = shelf.clear(look=lambda pair: set_locks(shelf.list, {shelf.full("two/live.jpg"): True}) and None)
    assert {"two/live.jpg", "two/live.mov"} <= shelf.on_disk()
    assert (last["files"], last["left"]) == (1, {"decided": 2})


@pytest.mark.parametrize(("away", "reason"), [("one", "staying_file_gone"), ("two", "already_gone")])
def test_a_drive_that_is_away_for_a_moment_is_asked_again(make, away, reason):
    """Catches: a cable that came loose takes all files out of the offer until a new scan."""
    shelf = make({"two/b.jpg": ("one/a.jpg", SAME_FILE)})
    os.rename(shelf.folder / away, shelf.folder / "unplugged")
    assert shelf.clear()["left"] == {"away": 1}
    os.rename(shelf.folder / "unplugged", shelf.folder / away)
    assert set(shelf.going()) == {"two/b.jpg"}
    os.remove(shelf.folder / away / ("a.jpg" if away == "one" else "b.jpg"))
    assert shelf.clear()["left"] == {reason: 1}
    assert shelf.going() == {}


def test_a_long_list_does_not_make_each_file_slow(make, monkeypatch):
    """Catches: the whole list is read again for each file, so 12,000 files wait a minute."""
    shelf = make({f"{n}.jpg": ("a.jpg", SAME_FILE) for n in range(5)})
    asked = []

    def counted(path):
        conn = copies_facts.open_to_read(path)
        conn.set_trace_callback(asked.append)
        return conn

    monkeypatch.setattr(cleaning, "open_to_read", counted)
    shelf.clear()
    with sqlite3.connect(shelf.list) as conn:
        plans = [conn.execute("EXPLAIN QUERY PLAN " + sql).fetchall() for sql in asked if "COALESCE(user_decision, '')" in sql]
    whole = [plan for plan in plans if any(step[3].startswith("SCAN") for step in plan)]
    assert len(whole) == 1
    assert len(plans) == 6


def test_a_new_scan_during_the_clearing_ends_it(make):
    """Its list may keep the other file of a pair."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})

    def look(pair):
        with sqlite3.connect(shelf.list) as conn:  # the file of a new scan has no such note
            conn.execute("DELETE FROM list_settings WHERE key = 'cleared'")
            conn.execute("UPDATE list_settings SET value = '{\"folders\": [], \"at\": \"later\", \"proof\": 1}' WHERE key = 'scanned'")
        return None

    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear(look=look)
    assert len(shelf.on_disk()) == 2
    assert cleaning.overview(shelf.list)["last"] is None, "the new list knows nothing of the old clearing"


def test_a_new_scan_while_windows_is_asked_gets_no_note_of_the_old_clearing(make, small_bin, monkeypatch):
    """Catches: the new list says at the next start that a clearing of it was interrupted."""
    shelf = make(THREE)

    def scan_meanwhile(drives):
        shelf.write(set())
        with sqlite3.connect(shelf.list) as conn:
            conn.execute("UPDATE list_settings SET value = '{\"folders\": [], \"at\": \"later\", \"proof\": 1}' WHERE key = 'scanned'")
        return dict.fromkeys(drives, 1000)

    monkeypatch.setattr(bin_room, "bin_rooms", scan_meanwhile)
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear("0.jpg")
    assert copies_facts.read_cleared(shelf.list) is None
    assert len(shelf.on_disk()) == 4


def test_an_app_that_was_closed_in_the_middle_says_what_went(make, monkeypatch):
    """Catches: after a restart nobody says that files are in the bin already, and at the end
    they are missing in the sum."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 10_000))
    shelf, write = make({f"{n}.jpg": ("a.jpg", SAME_FILE) for n in range(4)}), cleaning.write_cleared
    shelf.clear("0.jpg")
    progress = cleaning.Progress(shelf.list, 3)

    def look(pair):  # closed: only what was written before the first file is there
        monkeypatch.setattr(cleaning, "write_cleared", lambda path, value: None)
        if progress.done == 1:
            progress.stop.set()

    last = shelf.clear(progress=progress, look=look)
    assert (last["files"], last["bytes"], last["left"], last["interrupted"]) == (2, 100, {"interrupted": 1}, True)
    assert [place["bytes"] for place in last["places"].values()] == [3 * 50]
    monkeypatch.setattr(cleaning, "write_cleared", write)
    last = shelf.clear()
    assert (last["files"], last["left"], "interrupted" in last) == (1, {}, False)
    assert [place["bytes"] for place in last["places"].values()] == [4 * 50]


def test_what_went_before_an_error_is_written_down(make, monkeypatch):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    seen = []

    def look(pair):
        seen.append(pair)
        if len(seen) == 2:
            raise OSError("disk I/O error")
        return None

    with pytest.raises(OSError):
        shelf.clear(look=look)
    last = cleaning.overview(shelf.list)["last"]
    assert (last["files"], last["bytes"]) == (1, 50)


def test_the_numbers_add_up_when_a_clip_goes_after_its_photo_is_gone_already(make, monkeypatch):
    """The list did not take the photo, so the clearing stopped. Then the user goes on."""
    shelf = make(LIVE)
    with monkeypatch.context() as patch:
        patch.setattr(DeleteSession, "record_deleted", Mock(side_effect=sqlite3.OperationalError("full")))
        with pytest.raises(sqlite3.OperationalError):
            shelf.clear()
    assert shelf.on_disk() == {"one/live.jpg", "one/live.mov", "two/live.mov"}
    last = shelf.clear()
    assert shelf.on_disk() == {"one/live.jpg", "one/live.mov"}
    assert (last["files"], last["left"]) == (1, {"already_gone": 1})


def test_after_an_error_each_file_that_stays_has_its_own_reason(make, monkeypatch, bin_folder):
    """Nobody has pressed Stop, and the first file was in use before the error came."""
    shelf = make(dict.fromkeys(("b.jpg", "c.jpg", "d.jpg", "e.jpg"), ("a.jpg", SAME_FILE)))

    def trash(path):
        if path.endswith("b.jpg"):
            raise OSError("in use")
        shutil.move(path, bin_folder)

    monkeypatch.setattr(delete_service, "send2trash", trash)

    def look(pair):
        if pair.copy.file_path.endswith("d.jpg"):
            raise OSError("disk I/O error")
        return None

    with pytest.raises(OSError, match="disk I/O error"):
        shelf.clear(look=look)
    last = cleaning.overview(shelf.list)["last"]
    assert (last["files"], last["left"]) == (1, {"not_allowed": 1, "interrupted": 2})
    assert last["interrupted"]


def test_the_clearing_stops_at_a_file_that_misses_the_bin_and_leaves_one_that_would(make, monkeypatch, bin_folder):
    """Catches: Windows deletes for good what the page said goes to the Recycle Bin."""
    shelf = make(dict.fromkeys(("b.jpg", "c.jpg", "d.jpg", "e.jpg"), ("a.jpg", SAME_FILE)))

    def trash(path):
        if path.endswith("b.jpg"):
            raise NoBinForIt(None, "no bin", path)
        if path.endswith("d.jpg"):
            Path(path).unlink()
            raise GoneForGood(None, "not in the bin", path)
        shutil.move(path, bin_folder)

    monkeypatch.setattr(delete_service, "send2trash", trash)
    monkeypatch.setattr(deleted_places, "_have_missed", set())
    with pytest.raises(OSError, match=r"^gone_for_good:.*d\.jpg$"):
        shelf.clear()
    assert shelf.on_disk() == {"a.jpg", "b.jpg", "e.jpg"}
    last = cleaning.overview(shelf.list)["last"]
    assert (last["files"], last["left"]) == (2, {"no_bin_here": 1, "interrupted": 1})
    assert Path(last["past_bin"]).name == "d.jpg"
    [place] = last["places"].values()
    assert place["bytes"] * 2 == last["bytes"], "only c.jpg is in the bin"
    # The next one needs no better luck: the bin of this drive is not used again.
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear()
    assert shelf.on_disk() == {"a.jpg", "b.jpg", "e.jpg"}


def test_what_stays_on_a_drive_that_missed_a_file_is_said_with_the_name_of_the_drive(make, monkeypatch):
    """Catches: "this drive" on the last page, when nobody can see which one is meant."""
    shelf = make(dict.fromkeys(("X.jpg", "Y.jpg"), ("a.jpg", SAME_FILE)))
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: Path(path).name[0])
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN))
    monkeypatch.setattr(deleted_places, "_have_missed", {"X"})
    shelf.clear("Y.jpg")
    last = cleaning.overview(shelf.list)["last"]
    assert (last["files"], last["left"], last["left_drives"], last["missed_drives"]) == (1, {}, {}, {"X": 1})


def test_only_where_the_user_said_yes_or_the_nas_keeps_it_may_windows_go_past_its_bin(make, monkeypatch):
    """Catches: nothing on a NAS is ever cleared, for Windows has no bin there; or a file with a
    path that is too long is gone for good, for it was taken for one on the NAS."""
    shelf = make(dict.fromkeys(("X.jpg", "Y.jpg", "Z.jpg"), ("a.jpg", SAME_FILE)))
    bins = {"X": DriveBin(NAS_BIN), "Y": DriveBin(BIN), "Z": DriveBin(GONE)}
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: Path(path).name[0])
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: bins.get(drive, DriveBin(BIN)))
    allowed = {}

    def note(path, may_be_for_good=False):
        allowed[Path(path).name] = may_be_for_good
        Path(path).unlink()

    monkeypatch.setattr(delete_service, "send2trash", note)
    shelf.clear(for_good={"Z"})
    assert allowed == {"X.jpg": True, "Y.jpg": False, "Z.jpg": True}


def test_every_file_is_in_one_number_after_an_error_with_a_drive_that_is_over(make, monkeypatch):
    """Catches: the page says that 2 files went and 3 stay, when there were 7."""
    names = ("X0.jpg", "X1.jpg", "X2.jpg", "Y0.jpg", "Y1.jpg", "Y2.jpg", "Z0.jpg")
    shelf = make(dict.fromkeys(names, ("a.jpg", SAME_FILE)))
    bins = {"X": DriveBin(NAS_BIN), "Y": DriveBin(BIN), "Z": DriveBin(AWAY), "a": DriveBin(BIN)}
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: Path(path).name[0])
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: bins[drive])

    def look(pair):
        name = Path(pair.copy.file_path).name
        if name == "X1.jpg":
            bins["X"] = DriveBin(GONE)
        if name == "Y1.jpg":
            raise OSError("disk I/O error")

    with pytest.raises(OSError, match="disk I/O error"):
        shelf.clear(*names[:-1], look=look)
    last = cleaning.overview(shelf.list)["last"]
    assert (last["files"], last["left"]) == (2, {"no_bin": 2, "interrupted": 2, "away": 1})
    assert last["files"] + sum(last["left"].values()) + sum(last["left_drives"].values()) == len(names)
    assert shelf.on_disk() == {"a.jpg", "X1.jpg", "X2.jpg", "Y1.jpg", "Y2.jpg", "Z0.jpg"}


def test_a_list_that_stays_held_is_waited_for_once(make, monkeypatch, bin_folder):
    # Long enough to tell one wait from two on a busy machine, where the rest took a second.
    monkeypatch.setattr(list_file, "WAIT_SECONDS", 3)
    monkeypatch.setattr(list_file, "_WAIT_AGAIN_SECONDS", 0, raising=False)
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    with closing(sqlite3.connect(shelf.list, isolation_level=None)) as other:

        def trash(path):
            other.execute("BEGIN IMMEDIATE")  # held from here on
            shutil.move(path, bin_folder)

        monkeypatch.setattr(delete_service, "send2trash", trash)
        started = time.monotonic()
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            shelf.clear()
        assert time.monotonic() - started < 5.9
    assert shelf.on_disk() == {"a.jpg", "c.jpg"}


def test_what_cannot_come_back_goes_last_or_not_at_all(make, monkeypatch):
    copies = {f"{drive}{n}.jpg": ("a.jpg", SAME_FILE) for n in range(2) for drive in "XY"}
    shelf = make(copies)
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: Path(path).name[0])
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE if drive == "X" else NAS_BIN))
    order = []

    def look(pair):
        order.append(Path(pair.copy.file_path).name)
        return "not now"

    shelf.clear(look=look, for_good=["X"])
    assert [name[0] for name in order] == ["Y", "Y", "X", "X"]
    last = shelf.clear("Y0.jpg", "Y1.jpg")
    assert last["left_drives"] == {"X": 2}
    assert shelf.on_disk() == {"a.jpg", "X0.jpg", "X1.jpg"}


@pytest.fixture
def two_drives(make, monkeypatch) -> Shelf:
    """Two copies; the folder of one of them, below C:, leads to S:."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "more/c.jpg": ("a.jpg", SAME_FILE)})
    (shelf.folder / "S").mkdir()
    shutil.move(shelf.folder / "more", shelf.folder / "S/more")
    link(shelf.folder / "more", shelf.folder / "S/more")

    def drive_of(path):
        return "S:" if "S" in Path(path).parts else "C:"

    monkeypatch.setattr(deleted_places, "drive_of", drive_of)
    monkeypatch.setattr(deleted_places, "_disk_of", drive_of)
    return shelf


def test_the_page_opens_without_a_look_at_any_folder_and_keeps_what_the_question_found(two_drives, monkeypatch):
    """Catches: a folder that leads to a NAS that sleeps holds up the first numbers; or a file that is
    too large for the bin where it really lies comes and goes on the page."""
    monkeypatch.setattr(deleted_places, "_led_to", {})
    monkeypatch.setattr(deleted_places, "is_fixed", lambda drive: True)
    bins = {"S:": DriveBin(BIN, 40), "C:": DriveBin(BIN, 10_000)}
    monkeypatch.setattr(deleted_places, "drive_bin", bins.__getitem__)
    looked = []
    really = deleted_places._leads_elsewhere
    monkeypatch.setattr(deleted_places, "_leads_elsewhere", lambda folder: looked.append(folder) or really(folder))

    def shown(part):
        found = cleaning.overview(two_drives.list, part)
        return found["too_large"], {Path(pair["copy"]["path"]).name: pair["drive"] for pair in found["pairs"]}

    assert shown("first") == shown("all") == (0, {"b.jpg": "C:", "c.jpg": "C:"})
    assert looked == []
    assert shown("question") == (1, {"b.jpg": "C:"})
    looked.clear()
    assert shown("first") == shown("all") == (1, {"b.jpg": "C:"})
    assert looked == []


@pytest.mark.parametrize("missed", [set(), {"S:"}], ids=["", "its bin missed a file"])
@pytest.mark.parametrize("now", [DriveBin(BIN, 10_000), DriveBin(NAS_BIN), DriveBin(GONE)], ids=str)
def test_what_stays_in_a_folder_that_did_not_answer_says_so(two_drives, monkeypatch, now, missed):
    """Catches: the NAS behind a folder sleeps while the user is asked and wakes up a moment later,
    and the last page says that the user left its files out, or that a bin is full."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: now if drive == "S:" else DriveBin(BIN, 10_000))
    monkeypatch.setattr(deleted_places, "_have_missed", missed)
    last = two_drives.clear("b.jpg", away=[two_drives.full("more")])
    assert (last["files"], last["left"], last["left_drives"]) == (1, {"away": 1}, {})


def test_a_copy_in_a_folder_that_leads_to_a_stick_is_not_promised_the_bin(two_drives, monkeypatch):
    """Catches: the path begins with C:, so the page says "Recycle Bin", and the copy is gone for good."""
    shelf = two_drives
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE if drive == "S:" else BIN))
    seen = cleaning.overview(shelf.list)
    assert {name: found["kind"] for name, found in seen["drives"].items()} == {"C:": "bin", "S:": "gone"}
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear()
    last = shelf.clear("b.jpg")
    assert (last["files"], last["left_drives"]) == (1, {"S:": 1})
    assert shelf.on_disk() == {"a.jpg", "S/more/c.jpg"}
    assert shelf.clear(for_good=["S:"])["places"].keys() == {"C:", "S:"}
    assert shelf.on_disk() == {"a.jpg"}


def test_originals_on_a_nas_that_goes_away_keep_the_clearing_waiting_only_once(make, monkeypatch):
    """Catches: the NAS with the originals is switched off, and each of 12,000 copies waits for it."""
    names = [f"C{n}.jpg" for n in range(6)]
    shelf = make(dict.fromkeys(names, ("nas/a.jpg", SAME_FILE)))
    is_off = []
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: "N:" if "nas" in Path(path).parts else "C:")
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(AWAY if drive == "N:" and is_off else BIN))
    monkeypatch.setattr(bin_room, "_AGAIN_AFTER_S", 0)
    seen = looks_at(shelf.folder / "nas", monkeypatch)
    send = delete_service.send2trash

    def switch_off(path):
        send(path)
        if not is_off:
            os.rename(shelf.folder / "nas", shelf.folder / "unplugged")
            is_off.append(True)
            seen.clear()

    monkeypatch.setattr(delete_service, "send2trash", switch_off)
    last = shelf.clear()
    assert (last["files"], last["left"]) == (1, {"away": 5})
    assert len([path for path in seen if path.endswith("a.jpg")]) <= 2


def test_after_a_crash_the_places_are_where_the_files_really_were(two_drives, monkeypatch):
    """Catches: the page cannot be opened any more after the app was closed while it cleared
    a folder that leads to another disk."""
    write, written = cleaning.write_cleared, []
    monkeypatch.setattr(cleaning, "write_cleared", lambda path, last: None if written else written.append(write(path, last)))
    last = two_drives.clear()
    assert last["interrupted"] and all(place["bytes"] > 0 for place in last["places"].values())
    assert last["places"].keys() == {"C:", "S:"}


def test_a_drive_that_does_not_answer_keeps_its_copies_also_when_it_is_named(make, monkeypatch):
    """Catches: a NAS that sleeps is taken for a drive without a bin, and one tick deletes for good."""
    shelf = make(dict.fromkeys(("X0.jpg", "Y0.jpg", "Y1.jpg"), ("a.jpg", SAME_FILE)))
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: Path(path).name[0])
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.2)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: time.sleep(1) if drive == "Y" else DriveBin(BIN))
    assert cleaning.overview(shelf.list)["drives"]["Y"]["kind"] == "away"
    with pytest.raises(ValueError, match="list_changed"):  # the page then reads the list again
        shelf.clear(for_good=["Y"])
    assert len(shelf.on_disk()) == 4

    last = shelf.clear("X0.jpg")
    assert (last["files"], last["left"], last["left_drives"]) == (1, {"away": 2}, {})
    assert shelf.on_disk() == {"a.jpg", "Y0.jpg", "Y1.jpg"}


# ------------------------------------------------------------ the room in the bin


@pytest.fixture
def small_bin(monkeypatch, bin_folder):
    """A bin of 160 bytes, and 50 of them are taken: two more files fit."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 160))
    monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 0)
    monkeypatch.setattr(bin_room, "_PAUSE_PER_LOOK", 0)
    (bin_folder / "thrown away last week.txt").write_bytes(b"x" * 50)
    return bin_folder


THREE = {f"{n}.jpg": ("a.jpg", SAME_FILE) for n in range(3)}


def test_nothing_goes_when_more_was_agreed_to_than_fits_in_the_bin(make, small_bin):
    """Catches: Windows makes room and deletes for good what the user threw away last week."""
    shelf = make(THREE)
    with pytest.raises(ValueError, match="no_room"):
        shelf.clear()
    assert len(shelf.on_disk()) == 4


def test_nothing_goes_when_the_bin_is_turned_off_at_the_very_start(make, small_bin, monkeypatch):
    """Catches: a bin that is not there any more counts as one without a limit."""
    shelf = make(THREE)
    monkeypatch.setattr(bin_room, "bin_rooms", lambda drives: {})
    with pytest.raises(ValueError, match="no_room"):
        shelf.clear("0.jpg")
    assert len(shelf.on_disk()) == 4


def test_two_photos_that_share_a_clip_go_only_together(make, small_bin, monkeypatch):
    """Catches: the clip fits with the first photo and goes, and the second one stays without it."""
    shelf = make({
        "two/live.jpg": ("one/live.jpg", SAME_FILE), "two/live.mov": ("one/live.mov", SAME_FILE),
        "two/live2.jpg": ("one/live.jpg", SAME_PHOTO), "b.jpg": ("a.jpg", SAME_FILE),
    })
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 1000))
    units = {Path(pair["copy"]["path"]).name: pair["unit"] for pair in cleaning.overview(shelf.list)["pairs"]}
    assert units["live.jpg"] == units["live2.jpg"] is not None and units["b.jpg"] is None
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear("two/live.jpg", files=2)
    with pytest.raises(ValueError, match="list_changed"):
        shelf.clear("two/live2.jpg", files=1)
    assert shelf.clear("two/live.jpg", "two/live2.jpg", files=3)["files"] == 3


def test_what_has_no_room_stays_and_goes_once_the_bin_is_empty(make, small_bin):
    shelf = make(THREE)
    last = shelf.clear("0.jpg", "1.jpg")
    assert (last["files"], last["left"], last["left_drives"]) == (2, {"no_room": 1}, {})
    assert shelf.on_disk() == {"a.jpg", "2.jpg"}
    for file in small_bin.iterdir():
        file.unlink()
    last = shelf.clear("2.jpg")
    assert (last["files"], last["left"]) == (1, {})
    assert [place["bytes"] for place in last["places"].values()] == [50], "what the user has emptied is not in the bin"


@pytest.mark.parametrize(("answers", "gone"), [
    pytest.param([None, 0, 0, 0], 3, id="late at the start"),
    pytest.param([0, None, None, 0], 3, id="late for a while"),
    pytest.param([0, None, None, None, None], 2, id="silent for good"),
    pytest.param([None, None], 0, id="silent at the start"),
])
def test_one_missing_answer_of_windows_does_not_end_the_clearing(make, small_bin, monkeypatch, answers, gone):
    """Catches: a busy computer answers late once, and thousands of files are left with a wrong reason."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 10_000))
    shelf, said = make(THREE), iter(answers)
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: next(said, 0))
    if gone:
        last = shelf.clear()
        assert (last["files"], last["left"]) == (gone, {"room_unknown": 3 - gone} if gone < 3 else {})
    else:
        with pytest.raises(ValueError, match="room_unknown"):
            shelf.clear()
    assert len(shelf.on_disk()) == 4 - gone


def test_the_result_does_not_call_a_bin_full_that_says_nothing(make, small_bin, monkeypatch):
    """Catches: "empty the Recycle Bin", says the page about a drive of which Windows says nothing."""
    shelf = make({"C1.jpg": ("a.jpg", SAME_FILE), "D1.jpg": ("a.jpg", SAME_FILE)})
    monkeypatch.setattr(deleted_places, "drive_of", lambda path: Path(path).name[0])
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: None if drive == "D" else 0)
    assert shelf.clear("C1.jpg")["left"] == {"room_unknown": 1}


def test_a_copy_that_does_not_fit_in_a_smaller_bin_is_too_large(make, small_bin, monkeypatch):
    """Catches: Windows deletes it for good at once."""
    shelf = make(THREE)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 1000))
    seen = []

    def look(pair):
        seen.append(pair)
        if len(seen) == 2:
            monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 40))
            for file in small_bin.iterdir():
                file.unlink()
        return None

    last = shelf.clear(look=look)
    assert (last["files"], last["left"]) == (1, {"too_large": 1, "no_room": 1})


def test_a_larger_bin_is_told_right_at_the_end(make, small_bin, monkeypatch):
    """Catches: the page hides that files are in the bin, as it goes by the size of the first time."""
    shelf = make(THREE)
    shelf.clear("0.jpg", "1.jpg")
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 1000))
    last = shelf.clear("2.jpg")
    assert [(place["bytes"], place["size"]) for place in last["places"].values()] == [(150, 990)]


def test_the_end_is_written_down_before_the_bin_is_asked_again(make, small_bin, monkeypatch):
    """Catches: the app is closed while a bin does not answer, and nobody knows what happened."""
    shelf, seen = make(THREE), []
    monkeypatch.setattr(cleaning, "bins_used", lambda drives: seen.append(copies_facts.read_cleared(shelf.list)) or {})
    shelf.clear("0.jpg")
    assert seen[0]["files"] == 1


@pytest.mark.parametrize(("change", "reason"), [("another program", "no_room"), ("the bin is off", "no_bin")])
def test_a_bin_that_fills_up_meanwhile_ends_the_clearing(make, small_bin, monkeypatch, change, reason):
    """Catches: the first files of this clearing are gone for good, though the page says they can come back."""
    shelf = make({"0.jpg": ("a.jpg", SAME_FILE), "1.jpg": ("a.jpg", SAME_FILE)})

    def look(pair):
        if pair.copy.file_path.endswith("1.jpg"):
            if change == "another program":
                (small_bin / "by another program").write_bytes(b"x" * 20)
            else:
                monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE))
        return None

    last = shelf.clear(look=look)
    assert shelf.on_disk() == {"a.jpg", "1.jpg"}
    assert (last["files"], last["left"]) == (1, {reason: 1})
    assert set(shelf.going()) == {"1.jpg"}, "it is offered again"


@pytest.mark.parametrize(("then", "reason"), [
    pytest.param(lambda drive: DriveBin(GONE), "no_bin", id="switched off"),
    pytest.param(lambda drive: time.sleep(1), "away", id="no answer"),
])
def test_a_nas_that_loses_its_bin_meanwhile_ends_the_clearing(make, monkeypatch, then, reason):
    """Catches: the page says that the files go to the recycle bin of the NAS, and they are gone for good."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.2)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(NAS_BIN))
    shelf, seen = make(THREE), []

    def look(pair):
        seen.append(pair)
        if len(seen) == 2:
            monkeypatch.setattr(deleted_places, "drive_bin", then)
        return None

    last = shelf.clear(look=look)
    assert shelf.on_disk() == {"a.jpg", "1.jpg", "2.jpg"}
    assert (last["files"], last["left"]) == (1, {reason: 2})
    assert len(seen) == 2, "the rest is not read any more: it stays anyway"

    # The user agrees to it now: the page must not say that these lie in a bin.
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(GONE))
    [place] = shelf.clear(for_good=[""] if os.name != "nt" else [os.path.splitdrive(shelf.list)[0].upper()])["places"].values()
    assert (place["kind"], place["bytes"]) == (GONE, 100)


def test_a_live_photo_without_room_for_its_clip_stays_whole(make, small_bin, monkeypatch):
    """Catches: the photo takes the last room, and its clip is left alone."""
    shelf = make({"two/live.jpg": ("one/live.jpg", SAME_FILE), "two/live.mov": ("one/live.mov", SAME_FILE)})
    photo, clip = (os.path.getsize(shelf.full(f"two/live.{end}")) for end in ("jpg", "mov"))
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 60 + photo + clip))

    def look(pair):
        (small_bin / "by another program").write_bytes(b"x" * clip)

    last = shelf.clear(look=look)
    assert {"two/live.jpg", "two/live.mov"} <= shelf.on_disk()
    assert last["left"] == {"no_room": 2}


def test_a_clearing_does_not_ask_windows_about_the_bin_for_each_file(make, small_bin, monkeypatch):
    """Catches: with 10,000 files in the bin, each of the next ones waits for a second."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 10_000))
    monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 60)
    asked = []
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: asked.append(drive) or 0)
    make(THREE).clear()
    assert len(asked) == 2, "at the start, and for the page at the end"


def test_what_went_in_counts_until_windows_is_asked_again(monkeypatch):
    monkeypatch.setattr(bin_room, "_LOOK_EVERY_S", 60)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 90))
    monkeypatch.setattr(deleted_places, "bin_used", lambda drive: 0)
    room = bin_room.BinRoom(["D:"])
    assert [room.take("D:", size) for size in (50, 50, 10)] == [True, False, False], "after a no, no more"


def test_the_room_in_a_bin(monkeypatch):
    bins = {"C:": DriveBin(BIN, 1000), "D:": DriveBin(BIN, 1000), "E:": DriveBin(BIN, 1000), "F:": DriveBin(BIN), "S:": DriveBin(GONE)}
    monkeypatch.setattr(deleted_places, "drive_bin", bins.__getitem__)
    monkeypatch.setattr(deleted_places, "bin_used", {"C:": 400, "D:": 2000, "E:": None}.get)
    # A hundredth is spared. D: is over full, of E: nobody can say, F: has no known size.
    assert deleted_places.bin_rooms(list(bins)) == {"C:": 590, "D:": 0, "E:": None}


def test_a_disk_that_is_late_has_not_lost_its_bin(monkeypatch):
    """Catches: one slow answer about the settings of a bin counts as "turned off" and ends it."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.05)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: time.sleep(0.5) or DriveBin(BIN, 1000))
    assert deleted_places.bin_rooms(["D:"]) == {"D:": None}


def test_asking_one_disk_again_keeps_the_answer_of_the_other(monkeypatch):
    answers = [{"C:": 500, "D:": None}, {"C:": None, "D:": 500}]
    monkeypatch.setattr(bin_room, "bin_rooms",
                        lambda drives: {drive: found for drive, found in answers.pop(0).items() if drive in drives})
    assert bin_room.BinRoom(["C:", "D:"]).holds({"C:": 500, "D:": 500})


def test_a_disk_of_which_windows_says_nothing_is_looked_at(tmp_path):
    """Catches: a disk where nothing was ever deleted counts as full, so it can never be cleared."""
    assert deleted_places.used_by_its_notes(str(tmp_path)) == 0, "no folder for the bin yet"
    folder = tmp_path / "$Recycle.Bin" / "S-1-5-21"
    folder.mkdir(parents=True)
    (folder / "desktop.ini").write_bytes(b"x" * 100)
    assert deleted_places.used_by_its_notes(str(tmp_path)) == 0, "the folder of an empty bin"
    for name, size in (("$IABC.JPG", 3_000_000_000), ("$IDEF.JPG", 7), ("$IOLD.JPG", 10**12)):
        (folder / name).write_bytes((2).to_bytes(8, "little") + size.to_bytes(8, "little") + b"date and name")
    (folder / "$RABC.JPG").write_bytes(b"the file")
    (folder / "$RDEF.JPG").mkdir()  # a folder that was deleted; and the third file is long gone
    assert deleted_places.used_by_its_notes(str(tmp_path)) == 3_000_000_007
    assert deleted_places.used_by_its_notes(str(tmp_path / "no disk")) is None


# ---------------------------------------------------------------------- the routes


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(frontend_dist=tmp_path / "none"), base_url="http://127.0.0.1") as client:
        yield client


def _yes(shelf: Shelf, *names: str) -> dict:
    return {"list_path": shelf.list, "files": len(names), "paths": [shelf.full(name) for name in names]}


def _in_the_library(shelf: Shelf) -> Library:
    library = Library()
    library.keep([SeenFile(path, 1, 1, path, None, "photo") for path in map(shelf.full, shelf.on_disk())])
    return library


def _until_it_knows_only(library: Library, *paths: str) -> None:
    until = time.monotonic() + 5
    while set(library.paths()) != set(paths):
        assert time.monotonic() < until, library.paths()
        time.sleep(0.02)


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
    refused = client.post("/api/cleaning/clear", json=_yes(shelf, "b.jpg", "c.jpg"))
    assert refused.status_code == 403, "a list nobody opened"
    found = client.get("/api/cleaning", params={"list_path": shelf.list}).json()["found"]
    assert len(found["pairs"]) == 2
    keep = {"list_path": shelf.list, "path": shelf.full("b.jpg"), "keep": True}
    assert client.post("/api/cleaning/keep", json=keep).status_code == 200
    assert client.post("/api/cleaning/keep", json={**keep, "path": "nothing"}).status_code == 404
    library = _in_the_library(shelf)
    assert client.post("/api/cleaning/clear", json=_yes(shelf, "c.jpg")).status_code == 202
    assert _until_done(client) == {
        "running": False, "list_path": shelf.list, "total": 1, "done": 1, "bytes": 50, "error": None,
    }
    assert shelf.on_disk() == {"a.jpg", "b.jpg"}
    _until_it_knows_only(library, shelf.full("a.jpg"), shelf.full("b.jpg"))


def test_what_the_full_view_deletes_is_gone_from_the_library_too(client, make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    client.get("/api/cleaning", params={"list_path": shelf.list})
    library = _in_the_library(shelf)
    assert client.post("/api/execute", json={"manifest_path": shelf.list}).json()["success_paths"] == [shelf.full("b.jpg")]
    _until_it_knows_only(library, shelf.full("a.jpg"))


@pytest.mark.parametrize("way", ["clear", "execute"])
def test_no_small_picture_is_made_while_files_are_deleted(client, make, monkeypatch, way):
    """Catches: Windows does not let a file go that is being read, so a copy stays as "in use"."""
    copies = {f"copy {n}.jpg": (f"photo {n}.jpg", SAME_FILE) for n in range(6)}
    shelf = make(copies)
    client.get("/api/cleaning", params={"list_path": shelf.list})
    send, reading, refused = delete_service.send2trash, [], []
    picture = io.BytesIO()
    Image.new("RGB", (40, 30)).save(picture, "JPEG")

    def read(path: str, side: int, is_wanted) -> bytes:
        reading.append(path)
        time.sleep(0.1)
        reading.remove(path)
        return picture.getvalue()

    def trash(path: str, *agreed) -> None:
        refused.extend(reading)
        send(path, *agreed)
        time.sleep(0.02)

    monkeypatch.setattr(delete_service, "send2trash", trash)
    maker = client.app.state.picture_maker
    monkeypatch.setattr(maker, "_make", read)
    Library().keep([SeenFile(path, os.stat(path).st_size, os.stat(path).st_mtime_ns, path, None, "photo")
                    for path in map(shelf.full, sorted(shelf.on_disk()))])
    maker.look_again()
    _until(lambda: reading)

    if way == "clear":
        client.post("/api/cleaning/clear", json=_yes(shelf, *copies))
        assert _until_done(client)["done"] == 6
    else:
        assert len(client.post("/api/execute", json={"manifest_path": shelf.list}).json()["success_paths"]) == 6

    assert refused == []
    small = client.app.state.small_pictures
    _until(lambda: all(small.get(shelf.full(photo)) for photo, _ in copies.values()))  # it goes on by itself


def _until(is_so) -> None:
    until = time.monotonic() + 10
    while not is_so():
        assert time.monotonic() < until
        time.sleep(0.005)


def test_a_clip_on_a_share_goes_with_its_photo_also_when_their_originals_are_apart(client, make, monkeypatch):
    """Catches: only the folders of the photos are allowed, so the clip is left behind, with
    words that are not true."""
    shelf = make({"two/live.jpg": ("a/live.jpg", SAME_FILE), "two/live.mov": ("b/live.mov", SAME_FILE)})
    monkeypatch.setattr(path_safety, "is_share", lambda path: True)
    client.get("/api/cleaning", params={"list_path": shelf.list})
    client.post("/api/cleaning/clear", json={**_yes(shelf, "two/live.jpg"), "files": 2})
    assert _until_done(client)["done"] == 2
    assert shelf.on_disk() == {"a/live.jpg", "b/live.mov"}


def test_a_list_that_cannot_be_read_is_not_a_missing_one(client, make):
    """Catches: while another program holds the list, or after it was damaged, the page asks
    where to look as if there had never been a search."""
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    with closing(sqlite3.connect(shelf.list, isolation_level=None)) as other:
        other.execute("PRAGMA locking_mode = EXCLUSIVE")
        other.execute("BEGIN EXCLUSIVE")
        busy = client.get("/api/cleaning", params={"list_path": shelf.list})
    assert (busy.status_code, busy.json()["detail"]) == (503, {"code": "list_unreadable"})
    assert len(client.get("/api/cleaning", params={"list_path": shelf.list}).json()["found"]["pairs"]) == 1
    damaged = shelf.folder / "damaged.sqlite"
    damaged.write_bytes(b"no list" * 1000)
    answer = client.get("/api/cleaning", params={"list_path": str(damaged)})
    assert (answer.status_code, answer.json()["detail"]) == (422, {"code": "list_damaged"}), "to try again is no use"


def test_a_clearing_that_cannot_start_says_so(client, make):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE)})
    client.get("/api/cleaning", params={"list_path": shelf.list})
    client.post("/api/cleaning/clear", json={**_yes(shelf, "b.jpg"), "files": 7})
    assert _until_done(client)["error"] == "list_changed"
    client.app.state.execute_lock._locked = True
    assert client.post("/api/cleaning/clear", json=_yes(shelf, "b.jpg")).status_code == 409
    client.app.state.execute_lock._locked = False


def test_while_it_clears_nothing_else_deletes_and_stop_ends_it(client, make, monkeypatch):
    shelf = make({"b.jpg": ("a.jpg", SAME_FILE), "c.jpg": ("a.jpg", SAME_FILE)})
    works, is_going, may_go_on = delete_service.send2trash, threading.Event(), threading.Event()

    def slow(path):
        is_going.set()
        may_go_on.wait(10)
        works(path)

    monkeypatch.setattr(delete_service, "send2trash", slow)
    client.get("/api/cleaning", params={"list_path": shelf.list})
    client.post("/api/cleaning/clear", json=_yes(shelf, "b.jpg", "c.jpg"))
    assert is_going.wait(10)
    assert client.post("/api/cleaning/clear", json=_yes(shelf, "b.jpg", "c.jpg")).status_code == 409
    assert client.post("/api/execute", json={"manifest_path": shelf.list}).status_code == 409
    assert client.post("/api/cleaning/stop").json() == {"stopping": True}
    may_go_on.set()
    assert _until_done(client)["done"] == 1
    left = next(iter(shelf.on_disk() - {"a.jpg"}))
    assert client.post("/api/cleaning/clear", json=_yes(shelf, left)).status_code == 202, "free again"
    _until_done(client)
    assert shelf.on_disk() == {"a.jpg"}


def test_the_page_learns_the_room_only_of_disks(client, monkeypatch):
    """Catches: another page makes Windows sign in to a server of its choice."""
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: DriveBin(BIN, 160))
    mounted = "C:\\mnt\\more photos"  # a disk without a letter
    drives = ["D:", mounted, "\\\\SERVER\\SHARE", "C:\\\\SERVER\\SHARE", "D:\\..", "D:/a", ""]
    assert client.get("/api/cleaning/room", params={"drives": drives}).json() == {"D:": 159, mounted: 159}


def test_the_places_exist(client):
    places = client.get("/api/cleaning/places").json()
    assert places["list_path"].endswith("cleaning.sqlite")
    assert places["drives"]
    assert all(os.path.isdir(one["path"]) for one in [*places["folders"], *places["drives"]])


@pytest.mark.parametrize(
    "is_fixed, settings, expected",
    [
        (True, {"NukeOnDelete": 0, "MaxCapacity": 51_200}, DriveBin(BIN, 50 * 1024**3)),
        (True, {}, DriveBin(BIN, 5 * 1024**3)),  # nothing was ever deleted there: about a twentieth of the disk
        (True, {"NukeOnDelete": 1, "MaxCapacity": 51_200}, DriveBin(GONE)),
        (True, None, DriveBin(GONE)),
        (False, {"NukeOnDelete": 0, "MaxCapacity": 51_200}, DriveBin(GONE)),
    ],
    ids=["bin", "new disk", "user turned the bin off", "disk unknown to Windows", "stick or network"],
)
def test_the_bin_is_promised_only_where_windows_keeps_one(monkeypatch, is_fixed, settings, expected):
    monkeypatch.setattr(deleted_places.sys, "platform", "win32")
    monkeypatch.setattr(deleted_places, "drive_type", lambda drive: 3 if is_fixed else 2)
    monkeypatch.setattr(deleted_places, "_are_bins_off", lambda: False)
    monkeypatch.setattr(deleted_places.shutil, "disk_usage", lambda drive: SimpleNamespace(total=100 * 1024**3))
    monkeypatch.setattr(deleted_places, "_bin_settings", lambda drive: settings)
    monkeypatch.setattr(deleted_places.os.path, "isdir", lambda path: path == "Q:\\")
    assert drive_bin("Q:") == expected


def test_a_share_with_a_recycle_folder_keeps_what_is_deleted(monkeypatch, tmp_path):
    monkeypatch.setattr(deleted_places.sys, "platform", "win32")
    monkeypatch.setattr(deleted_places, "drive_type", lambda drive: 2 if drive == "S:" else 4)
    monkeypatch.setattr(deleted_places.os.path, "isdir", lambda path: path in ("Q:\\", "Q:\\#recycle", "R:\\", "S:\\", "S:\\#recycle"))
    assert drive_bin("Q:") == DriveBin(NAS_BIN)
    assert drive_bin("R:") == DriveBin(GONE)
    assert drive_bin("S:") == DriveBin(GONE), "a stick with a copy of the share: nothing puts files in that folder"
    assert drive_bin("T:") == DriveBin(AWAY), "a share that cannot be reached: it may have such a folder"


@pytest.mark.skipif(os.name != "nt", reason="asks Windows itself; elsewhere there is nobody to ask")
def test_windows_knows_the_bin_of_its_own_disk(monkeypatch):
    """The names and types of the calls: a wrong one says that no disk has a bin."""
    drive = os.environ["SystemDrive"]
    assert deleted_places.drive_type(drive) == 3
    assert not deleted_places._are_bins_off()
    assert deleted_places._bin_settings(drive) is not None
    monkeypatch.setattr(deleted_places, "drive_bin", drive_bin)
    monkeypatch.setattr(deleted_places, "bin_used", bin_used)
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 120)  # not a test of how busy the computer is
    monkeypatch.setattr(deleted_places, "_BIN_PATIENCE_S", 120)
    room = deleted_places.bin_rooms([drive])[drive]  # as the app asks: from a thread
    assert room is not None and room <= drive_bin(drive).holds


def test_a_drive_that_does_not_answer_keeps_nobody_waiting(monkeypatch):
    """A NAS that is switched off. Nobody could look, so it is not taken for a drive without a bin."""
    monkeypatch.setattr(deleted_places, "_PATIENCE_S", 0.2)
    monkeypatch.setattr(deleted_places, "drive_bin", lambda drive: time.sleep(5) if drive == "J:" else DriveBin(BIN))
    started = time.monotonic()
    assert deleted_places.drive_bins(["D:", "J:"]) == {"D:": DriveBin(BIN), "J:": DriveBin(AWAY)}
    assert time.monotonic() - started < 3
