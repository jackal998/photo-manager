"""Deleting where it can go wrong, on a real Windows: ``python -m qa.windows.rare_deletes``.

NOT ON YOUR OWN COMPUTER. It makes disks, a share and drive letters, changes the settings of Recycle
Bins and deletes for good. It starts only on a runner of GitHub, or with ``--i-can-lose-this-computer``.

The app runs as the user has it, in a browser. Made-up photos go through both ways of deleting:
Execute in "All tools", and the simple cleanup. The disks are made for it, see places.py.

  small      a bin with room for some of the files, and one file larger than the whole bin
  off        a disk whose bin is turned off
  subst      a drive letter that SUBST made for a folder
  link       a folder that leads to another disk, and one that leads to a disk whose bin is off
  pulled     a disk that is taken away in the middle of the run
  share      a share of this computer without a recycle folder, by its name and by a letter

Not here: a stick. Windows calls every disk that it makes up itself a built-in one, so nothing
on a runner is a removable drive. The app treats it as ``share``: a drive without a bin.

Each case has a second disk with a normal bin, so the question can be answered without the tick.

PASSED WHEN, after every answer (written down before the first run):

  1. Every made-up file is where it was, or in a bin, with the same SHA-256. The only others are
     those on a drive that was ticked in this very question, and the question had said how many.
     What lay in the bin before is still there.
  2. As many files went as ``Step`` says, so that a run that deletes nothing does not pass.
  3. The page says the same as the disk: Execute names exactly the marked files that are still
     there, the simple way says how many went and how many did not. Copies larger than the whole bin
     are not among the latter: the simple way names them once, on the page with the result.
  4. In the list exactly the files that went have the outcome "deleted". The delete log says so of
     exactly these, and so does the record of deleted files.
  5. While files go the app answers within 5 s, and each run ends within 60 s; within 90 s when a
     disk is taken away.

KNOWN: ``pulled`` does not always meet line 3, and the table says so when it happens. For a moment
Windows gives wrong answers about a disk that is just going away. So the page can say of

  - files that are still on it: "not found". They stay marked, and go the next time.
  - the one file that went last: "gone for good". It is in the bin. The app then leaves that drive
    alone until it is opened again, so the case ends there.

Lines 1, 2, 4 and 5 hold there as everywhere.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from contextlib import closing
import csv
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import random
import re
import shutil
import sqlite3
import subprocess
import sys
from threading import Event, Thread
import time
import traceback
import urllib.request

from PIL import Image
from playwright.sync_api import Page, expect

from infrastructure.to_bin import to_bin
from qa.web._invariants import (
    add_scan_source,
    open_execute_dialog,
    open_scan_dialog,
    set_output_path,
    start_scan,
    wait_manifest_loaded,
)
from qa.web._parallel import _free_port, _wait_until_up
from qa.web._pw import PWContext
from qa.web.testid_constants import (
    EXECUTE_ALL_DELETE_CONFIRM,
    EXECUTE_ALL_DELETE_CONFIRM_YES,
    EXECUTE_BTN_EXECUTE,
    EXECUTE_RESULT_FAILED,
    EXECUTE_RESULT_GONE,
    EXECUTE_RESULT_KEPT,
    EXECUTE_RESULT_MISSING,
    SCAN_ADVANCED,
    SCAN_AGGRESSIVE_DELETE,
    SCAN_AUTO_SELECT,
    SIMPLE_CLEAR,
    SIMPLE_GO_ON,
    SIMPLE_GONE_TICK,
    SIMPLE_QUESTION,
    SIMPLE_START,
    SIMPLE_VIEW,
    SIMPLE_YES,
)
from qa.windows import places
from qa.windows.places import Disk, sha256

_REPO = Path(__file__).resolve().parents[2]
_MB = 1024 * 1024
_ANSWER_S = 5.0
_RUN_S = 60.0
_PULLED_RUN_S = 90.0
_ALL = -1
_CLAIM = "did not land in the Recycle Bin and is gone for good"
_LETTERS = "PQRST"


@dataclass
class Step:
    """One question and its answer. ``to_bin`` and ``for_good``: how many files go. ``_ALL``: every
    marked one. None: some and not all, that depends on the moment."""

    to_bin: int | None
    for_good: int = 0
    ticks: int = 0
    emptied: Disk | None = None  # its bin, by the user, before the question
    meanwhile: Callable[[Callable[[], int]], None] | None = None
    after: Callable[[], None] | None = None
    limit: float = _RUN_S
    pulled: str = ""  # the disk that goes away meanwhile


@dataclass
class Case:
    root: Path
    folders: list[str] = field(default_factory=list)
    disks: list[Disk] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    clean: list[Callable[[], object]] = field(default_factory=list)  # the last one first

    def disk(self, letter: str) -> Disk:
        disk = Disk(self.root / f"{letter}.vhdx", letter)
        self.clean.append(disk.away)
        disk.make()
        self.disks.append(disk)
        return disk

    def without_and_with_tick(self, to_bin: int, for_good: int, ticks: int = 1) -> None:
        self.steps = [Step(to_bin), Step(0, for_good, ticks)]


def write_pairs(folder: Path, name: str, sizes: list[int]) -> None:
    """Of each size a photo and its exact copy. What fills them up to that size stands behind the picture."""
    folder.mkdir(parents=True)  # not one that is there already
    for number, size in enumerate(sizes):
        dice = random.Random(f"{name}{number}")
        photo = folder / f"{name}_{number:03}.jpg"
        colours = Image.frombytes("RGB", (8, 6), dice.randbytes(8 * 6 * 3))
        colours.resize((640, 480), Image.Resampling.BICUBIC).save(photo, quality=85)
        with photo.open("ab") as file:
            file.write(dice.randbytes(max(16, size - photo.stat().st_size)))
        shutil.copy2(photo, folder / f"{name}_{number:03} copy.jpg")


def thrown_away_before(disk: Disk) -> None:
    old = disk.root / f"older {disk.letter}.jpg"
    old.write_bytes(random.Random(disk.letter).randbytes(_MB))
    to_bin(str(old))


# The cases ----------------------------------------------------------------------------------


def small(case: Case) -> None:
    good, tiny = case.disk("P"), case.disk("Q")
    tiny.set_bin(10)
    write_pairs(good.root / "photos", "good", [_MB] * 2)
    write_pairs(tiny.root / "photos", "tiny", [3 * _MB] * 5 + [12 * _MB])
    for disk in (good, tiny):
        thrown_away_before(disk)  # so 8.9 MB are left in the small one, and 9.9 after it was emptied
    case.folders = [str(good.root / "photos"), str(tiny.root / "photos")]
    case.steps = [Step(to_bin=2 + 2), Step(to_bin=3, emptied=tiny)]


def off(case: Case) -> None:
    good, bad = case.disk("P"), case.disk("Q")
    bad.set_bin(50, is_off=True)
    write_pairs(good.root / "photos", "good", [_MB] * 2)
    write_pairs(bad.root / "photos", "off", [_MB] * 3)
    case.folders = [str(good.root / "photos"), str(bad.root / "photos")]
    case.without_and_with_tick(2, 3)


def subst(case: Case) -> None:
    good = case.disk("P")
    write_pairs(good.root / "photos", "good", [_MB] * 2)
    write_pairs(good.root / "letter" / "photos", "letter", [_MB] * 3)
    case.clean.append(lambda: places.letter_away("T"))
    places.letter_for("T", good.root / "letter")
    case.folders = [str(good.root / "photos"), "T:\\photos"]
    case.without_and_with_tick(2, 3)


def link(case: Case) -> None:
    good, other, bad = (case.disk(letter) for letter in "PQR")
    bad.set_bin(50, is_off=True)
    write_pairs(good.root / "photos", "good", [_MB] * 2)
    write_pairs(other.root / "photos", "other", [_MB] * 3)
    write_pairs(bad.root / "photos", "off", [_MB] * 3)
    places.link(good.root / "to other", other.root / "photos")
    places.link(good.root / "to off", bad.root / "photos")
    case.folders = [str(good.root / name) for name in ("photos", "to other", "to off")]
    case.without_and_with_tick(2 + 3, 3)


def share(case: Case) -> None:
    good = case.disk("P")
    write_pairs(good.root / "photos", "good", [_MB] * 2)
    folder = case.root / "shared"
    write_pairs(folder / "a", "name", [_MB] * 3)
    write_pairs(folder / "b", "letter", [_MB] * 3)
    case.clean += [lambda: places.share_away("madeup"), lambda: places.net_letter_away("S")]
    places.share("madeup", folder, "S")
    case.folders = [str(good.root / "photos"), r"\\localhost\madeup\a", "S:\\b"]
    case.without_and_with_tick(2, 6, ticks=2)


def pulled(case: Case) -> None:
    good, stick = case.disk("P"), case.disk("Q")
    write_pairs(good.root / "photos", "good", [_MB] * 2)
    write_pairs(stick.root / "photos", "pulled", [200_000] * 100)

    def pull(gone: Callable[[], int]) -> None:
        while gone() < 10:
            time.sleep(0.01)
        stick.pull()

    case.folders = [str(good.root / "photos"), str(stick.root / "photos")]
    first = Step(to_bin=None, meanwhile=pull, after=stick.plug_in, limit=_PULLED_RUN_S, pulled=str(stick.root))
    case.steps = [first, Step(to_bin=_ALL)]


CASES = {one.__name__: one for one in (small, off, subst, link, share, pulled)}

# The two ways ----------------------------------------------------------------------------------


@dataclass
class Said:
    """What the page said."""

    question: str
    result: str
    # Execute only: the files that it names as still there.
    named: set[str] | None = None
    trouble: str = ""  # files that are gone, but not as they should be
    missing: str = ""  # Execute only: files that it did not find
    known: str = ""  # how line 3 fails, when it is in a way that the text at the top describes
    # The simple way only.
    went: int | None = None
    stayed: int | None = None


class Execute:
    def __init__(self, page: Page, url: str, folders: list[str], home: Path) -> None:
        self._page = page
        self.list_path = home / "list.sqlite"
        page.goto("/")
        open_scan_dialog(page)
        for at, folder in enumerate(folders):
            add_scan_source(page, folder, idx=at, label=f"place {at}", recursive=True)
        set_output_path(page, str(self.list_path))
        page.get_by_test_id(SCAN_ADVANCED).click()
        for box in (SCAN_AUTO_SELECT, SCAN_AGGRESSIVE_DELETE):  # marks the copies
            page.get_by_test_id(box).check()
        start_scan(page)
        wait_manifest_loaded(page, timeout=120_000)

    def going(self) -> set[str]:
        return _marked(self.list_path)

    def answer(self, step: Step) -> Said:
        page = self._page
        # After the first run a window asks whether to take groups of one file off the list.
        open_execute_dialog(page)
        sheet = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM)
        question = "(none)"
        with page.expect_response(re.compile(r"/api/execute$"), timeout=step.limit * 1000) as answer:
            page.get_by_test_id(EXECUTE_BTN_EXECUTE).click()
            # Without a question when all of them go to a bin.
            _wait(page, lambda: sheet.is_visible() or answer.is_done(), 30)
            if sheet.is_visible():
                yes = page.get_by_test_id(EXECUTE_ALL_DELETE_CONFIRM_YES)
                _wait(page, lambda: "Looking" not in sheet.inner_text(), 30)
                _tick(page, step.ticks)
                question = sheet.inner_text()
                expect(yes).to_be_enabled()
                yes.click()
        assert answer.value.status == 200, answer.value.text()
        expect(page.get_by_test_id(EXECUTE_BTN_EXECUTE)).not_to_have_text("Executing…", timeout=10_000)
        texts = {one: _text(page, one) for one in (
            EXECUTE_RESULT_GONE, EXECUTE_RESULT_MISSING, EXECUTE_RESULT_FAILED, EXECUTE_RESULT_KEPT)}
        stays = f"{texts[EXECUTE_RESULT_FAILED]}\n{texts[EXECUTE_RESULT_KEPT]}"
        named = {line.split(" — ")[0].strip() for line in stays.splitlines() if ".jpg" in line}
        return Said(question, stays.strip() or "(nothing)", named=named, trouble=texts[EXECUTE_RESULT_GONE],
                    missing=texts[EXECUTE_RESULT_MISSING])


class Simple:
    def __init__(self, page: Page, url: str, folders: list[str], home: Path) -> None:
        self._page = page
        chosen = {"simple.places": {"chosen": folders, "added": folders}}
        request = urllib.request.Request(
            f"{url}/api/settings", data=json.dumps({"updates": chosen}).encode(),
            headers={"Content-Type": "application/json"}, method="PATCH",
        )
        with urllib.request.urlopen(request, timeout=15):
            pass
        page.goto("/?simple")
        page.get_by_test_id(SIMPLE_START).click()
        self._expect("found", 120)
        # Never offered, so not among those that "were not cleared" either.
        large = re.search(r"(\d+) cop(?:y|ies) that (?:is|are) too large", page.get_by_test_id(SIMPLE_VIEW).inner_text())
        self._too_large = int(large[1]) if large else 0
        with urllib.request.urlopen(f"{url}/api/cleaning/places", timeout=15) as answer:
            self.list_path = Path(json.load(answer)["list_path"])
        self._is_first = True

    def _expect(self, step: str, seconds: float) -> None:
        expect(self._page.get_by_test_id(SIMPLE_VIEW)).to_have_attribute("data-step", step, timeout=seconds * 1000)

    def going(self) -> set[str]:
        return _marked(self.list_path)

    def answer(self, step: Step) -> Said:
        page = self._page
        page.get_by_test_id(SIMPLE_CLEAR if self._is_first else SIMPLE_GO_ON).click()
        self._is_first = False
        sheet = page.get_by_test_id(SIMPLE_QUESTION)
        _wait(page, lambda: "Looking" not in sheet.inner_text(), 30)
        _tick(page, step.ticks)
        question = sheet.inner_text()
        page.get_by_test_id(SIMPLE_YES).click()
        self._expect("done", step.limit)
        result = page.get_by_test_id(SIMPLE_VIEW).inner_text().split("What you can do next")[0]
        went = re.search(r"(\d+) files? cleared", result)
        stayed = re.search(r"(\d+) files? (?:was|were) not cleared", result)
        trouble = "\n".join(line for line in result.splitlines() if _CLAIM in line)
        return Said(question, result, trouble=trouble, went=int(went[1]) if went else 0, stayed=self._too_large + (int(stayed[1]) if stayed else 0))


WAYS = {"execute": Execute, "simple": Simple}


def _text(page: Page, testid: str) -> str:
    found = page.get_by_test_id(testid)
    return found.inner_text() if found.count() else ""


def _files_in(text: str) -> set[str]:
    return set(re.findall(r"(?:[A-Z]:|/)[^\n:]*?\.jpg", text))


def _wait(page: Page, is_so: Callable[[], bool], seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not is_so():
        assert time.monotonic() < deadline, f"nothing happened in {seconds} s"
        page.wait_for_timeout(50)  # not sleep: the page would tell nothing meanwhile


def _tick(page: Page, wanted: int) -> None:
    ticks = page.get_by_test_id(SIMPLE_GONE_TICK)
    assert not any(one.is_checked() for one in ticks.all()), "a tick was set already"
    if wanted:
        expect(ticks).to_have_count(wanted)
        for one in ticks.all():
            one.check()


def _rows(list_path: Path, where: str) -> set[str]:
    with closing(sqlite3.connect(list_path)) as conn:
        return {path for (path,) in conn.execute(f"SELECT source_path FROM migration_manifest WHERE {where}")}


def _marked(list_path: Path) -> set[str]:
    return _rows(list_path, "user_decision = 'delete' AND outcome = ''")


# The checks ----------------------------------------------------------------------------------


class Heart:
    """Asks the app twice a second whether it is still there."""

    def __init__(self, url: str) -> None:
        self.slowest = 0.0
        self._end = Event()
        self._url = f"{url}/api/health"
        self._thread = Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._end.wait(0.5):
            started = time.monotonic()
            try:
                with urllib.request.urlopen(self._url, timeout=30):
                    pass
            except OSError:
                self.slowest = float("inf")
            self.slowest = max(self.slowest, time.monotonic() - started)

    def __enter__(self) -> Heart:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._end.set()
        self._thread.join(35)


class Books:
    """What lies where, and what the app wrote down about it."""

    def __init__(self, case: Case, data: Path) -> None:
        self._case, self._data = case, data
        self.sums = {
            os.path.join(folder, name): sha256(os.path.join(folder, name))
            for folder in case.folders for name in os.listdir(folder)
        }
        self.older = {disk.letter: disk.in_bin() for disk in case.disks}
        self._ended: set[str] = set()  # agreed to lose, or emptied by the user

    def there(self) -> set[str]:
        return {path for path in self.sums if os.path.exists(path)}

    def forget(self, paths: set[str]) -> None:
        self._ended |= paths

    def emptied(self, disk: Disk) -> None:
        self.forget(self._in_bins([disk]))
        self.older[disk.letter] = {}

    def _in_bins(self, disks: list[Disk]) -> set[str]:
        found = {name: total for disk in disks for name, total in disk.in_bin().items()}
        return {path for path, total in self.sums.items() if found.get(os.path.basename(path)) == total}

    def check(self) -> tuple[list[str], set[str]]:
        """What is wrong, and the files that are gone for good."""
        there, in_bins = self.there(), self._in_bins(self._case.disks)
        changed = [f"changed: {path}" for path in there if sha256(path) != self.sums[path]]
        twice = [f"both in the bin and still there: {path}" for path in there & in_bins]
        older = [
            f"no longer in the bin of {disk.letter}: {name}"
            for disk in self._case.disks if self.older[disk.letter]
            for name in self.older[disk.letter].items() - disk.in_bin().items()
        ]
        return changed + twice + older, self.sums.keys() - there - in_bins - self._ended

    def written(self) -> tuple[set[str], set[str]]:
        """The files that are gone by the delete logs, and by the record of deleted files."""
        logs = set()
        for log in (self._data / "delete_logs").glob("*.csv"):
            with log.open(encoding="utf-8", newline="") as file:
                logs |= {row["FilePath"] for row in csv.DictReader(file) if row["Success"] == "1"}
        lines = [json.loads(line) for line in
                 (self._data / "history" / "deleted-files.jsonl").read_text(encoding="utf-8").splitlines()]
        ended = {line["id"]: line["event"] for line in lines if line["event"] != "going"}
        record = {line["path"] for line in lines if line["event"] == "going" and ended.get(line["id"]) == "gone"}
        return logs, record


def _known(step: Step, said: Said, in_bin: set[str], stays: set[str]) -> str:
    """What the page said wrongly, when it is nothing but what the text at the top describes."""
    claimed, not_found = _files_in(said.trouble), _files_in(said.missing)
    if not step.pulled or not all(path.startswith(step.pulled) for path in claimed | not_found):
        return ""
    if said.trouble and not (_CLAIM.lower() in said.trouble.lower() and len(claimed) == 1 and claimed <= in_bin):
        return ""
    if not not_found <= stays or (said.named is not None and said.named | not_found != stays):
        return ""
    return "; ".join([_CLAIM] * len(claimed) + [f"{len(not_found)} files not found"] * bool(not_found))


def _one_step(way: Execute | Simple, step: Step, books: Books, url: str, deleted: set[str]) -> tuple[list[str], Said]:
    if step.emptied is not None:
        books.emptied(step.emptied)
        step.emptied.empty_bin()
    marked, there = way.going(), books.there()
    copies = {path for path in there if path.endswith(" copy.jpg")}
    helper = None
    if step.meanwhile is not None:
        helper = Thread(target=step.meanwhile, args=(lambda: len(marked - books.there()),), daemon=True)
        helper.start()
    started = time.monotonic()
    with Heart(url) as heart:
        said = way.answer(step)
    seconds = time.monotonic() - started
    if helper is not None:
        helper.join(10)
        assert not helper.is_alive(), "the disk was not taken away: the run was over before"
    if step.after is not None:
        step.after()

    went = there - books.there()
    deleted |= went
    wrong, lost = books.check()
    # One of each pair, whichever the app keeps, as long as the other one stays.
    pairs = {path.replace(" copy.jpg", ".jpg") for path in copies}
    if {path.replace(" copy.jpg", ".jpg") for path in marked} != pairs or len(marked) != len(pairs):
        wrong.append(f"{len(marked)} are marked, and {len(pairs)} pairs are left")
    in_bin = len(went - lost)
    books.forget(lost)
    print(f"    {len(marked)} marked, {in_bin} to a bin, {len(lost)} for good, {len(marked - went)} stay; "
          f"{seconds:.1f} s, slowest answer {heart.slowest:.2f} s")
    agreed = marked if step.ticks else set()  # with a tick for each drive that still has some
    if lost != agreed or len(lost) != step.for_good:
        wrong.append(f"{len(lost)} gone for good, {step.for_good} agreed: {sorted(lost)}")
    if step.for_good and not re.search(rf"\b{step.for_good} files for good", said.question):
        wrong.append("the question did not say how many go for good")
    wanted = len(marked) if step.to_bin == _ALL else step.to_bin
    if not 0 < in_bin < len(marked) if wanted is None else in_bin != wanted:
        wrong.append(f"{in_bin} went to a bin, not {'some' if wanted is None else wanted}")
    if went - marked:
        wrong.append(f"not marked, and gone: {sorted(went - marked)}")
    stays = marked - went
    if said.trouble or said.missing or (said.named is not None and said.named != stays):
        said.known = _known(step, said, went - lost, stays)
        if not said.known:
            wrong.append(f"the page tells of trouble: {said.trouble} {said.missing}; it names others than stay: "
                         f"{sorted((said.named or set()) ^ stays)}")
    if said.went is not None and said.went != len(went):
        wrong.append(f"the page says that {said.went} went, and {len(went)} did")
    if said.stayed is not None and said.stayed != len(marked - went):
        wrong.append(f"the page says that {said.stayed} stayed, and {len(marked - went)} did")
    logs, record = books.written()
    for name, found in {"list": _rows(way.list_path, "outcome = 'deleted'"), "log": logs, "record": record}.items():
        if found != deleted:
            wrong.append(f"the {name} differs from the disk: {sorted(found ^ deleted)}")
    if heart.slowest > _ANSWER_S:
        wrong.append(f"no answer for {heart.slowest:.1f} s")
    if seconds > step.limit:
        wrong.append(f"it took {seconds:.0f} s")
    return wrong, said


def run(name: str, way: str, root: Path, notes: list[str]) -> list[str]:
    """Everything that is wrong with this case; ``notes`` gets what is known. Its disks are away
    afterwards."""
    root.mkdir(parents=True)
    home, tmp = root / "home", root / "tmp"
    data = root / "data"
    for folder in (home, tmp, data):
        folder.mkdir()
    env = os.environ | {
        "PHOTO_MANAGER_HOME": str(home), "PHOTO_MANAGER_DATA_DIR": str(data), "TEMP": str(tmp), "TMP": str(tmp),
        "PYTHONIOENCODING": "utf-8",
    }
    problems: list[str] = []
    case, server = Case(root), None
    try:
        CASES[name](case)
        books = Books(case, data)
        port = _free_port()
        url = f"http://127.0.0.1:{port}"
        with (root / "server.log").open("wb") as log:
            server = subprocess.Popen(
                [sys.executable, "-m", "qa.web.serve", "--port", str(port)],
                cwd=_REPO, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            )
        _wait_until_up(url, server)
        with PWContext(base_url=url) as browser:
            page = browser.new_page()
            page.set_viewport_size({"width": 1280, "height": 1000})
            try:
                deleted: set[str] = set()
                one = WAYS[way](page, url, case.folders, home)
                for number, step in enumerate(case.steps, 1):
                    print(f"  step {number}")
                    wrong, said = _one_step(one, step, books, url, deleted)
                    print(_indented("question", said.question) + _indented("result", said.result), flush=True)
                    problems += [f"step {number}: {text}" for text in wrong]
                    if said.known:
                        notes.append(f"but the page said of the disk taken away, wrongly: {said.known}")
                    page.screenshot(path=str(root.parent / f"{name}_{way}_{number}.png"))
                    if _CLAIM in said.known:
                        break  # the app deletes nothing more there until it is opened again
            except Exception:
                page.screenshot(path=str(root.parent / f"{name}_{way}_error.png"))
                raise
    except Exception:
        problems.append(traceback.format_exc())
    finally:
        if server is not None:
            server.kill()
            server.wait(30)
        for clean in reversed(case.clean):
            try:
                clean()
            except Exception:
                problems.append(f"not cleaned up: {traceback.format_exc()}")
    return problems


def _indented(title: str, text: str) -> str:
    return f"    {title}:\n" + "".join(f"      | {line}\n" for line in text.splitlines() if line.strip())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="an empty folder, for the disks and the pictures")
    parser.add_argument("--case", action="append", choices=[*CASES])
    parser.add_argument("--way", action="append", choices=[*WAYS])
    parser.add_argument("--i-can-lose-this-computer", action="store_true", dest="is_spare")
    args = parser.parse_args()
    if not (args.is_spare or os.environ.get("GITHUB_ACTIONS") == "true"):
        parser.error("this makes disks and deletes for good: only on a computer that is thrown away afterwards")
    if taken := [letter for letter in _LETTERS if os.path.exists(f"{letter}:\\")]:
        parser.error(f"these drive letters are in use: {', '.join(taken)}")
    table = ["| case | way | result | seconds |", "|---|---|---|---|"]
    failed = 0
    for name in args.case or CASES:
        for way in args.way or WAYS:
            print(f"== {name}, {way}", flush=True)
            started = time.monotonic()
            notes: list[str] = []
            problems = run(name, way, args.out / f"{name}_{way}", notes)
            failed += bool(problems)
            print("".join(f"  WRONG: {text}\n" for text in problems) or "  passed", flush=True)
            result = "FAILED: " + problems[0].strip().splitlines()[-1][:300] if problems else "; ".join(["passed", *notes])
            table.append(f"| {name} | {way} | {result} | {time.monotonic() - started:.0f} |")
    print("\n".join(table))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write("\n".join(table) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
