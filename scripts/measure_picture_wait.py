"""How long does somebody wait for the pictures in "Decide one by one"? Measures it on a real list.

    python scripts/measure_picture_wait.py --list "<the list file>" --out result.json

Needs the page as it is now (``npm run build`` in ``frontend``) and Playwright.

It opens a copy of the list in a browser without a window and goes through 50 groups with
Enter. From the key it takes the time until

* ``group``: the next group is on the screen, with or without pictures,
* ``first``: every picture is there, some of them still the small one that the scan made,
* ``sharp``: every picture is there in its final size.

There are four runs, with 50 other groups for each way:

* ``at once``: Enter as soon as the pictures are there and the app takes the key (0.3 s).
* ``looking``: Enter ``--pause`` seconds after the pictures are there, as a person looks.
* ``new``: no large picture was made before. The small ones the scan made are there: they are
  taken from the cache of the app, which is only read.
* ``known``: the same groups again, the app started anew, with the large pictures in its cache.

Windows and the NAS remember what was read, so ``new`` is right only the first time, and only
for groups nobody has looked at since the computer was started. ``--skip`` passes over the
groups of an earlier run.

The groups go in the order of the app, the largest first, and the two ways take turns with
them. The order is found out before, with made-up pictures, so that no photo is read for it.
That gives ``without photos``, the time the page itself takes.

It only reads the photos and the list, and one byte of one more photo from each drive, to wake
it. Give it a copy of the list all the same: SQLite can leave two small files beside a list that
it reads. It writes its result, and a temporary folder that it removes again. The result and what it prints hold numbers
only, no names and no paths.
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterator
import contextlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

WAYS = ("at once", "looking")
# The page reads two groups ahead, so each way needs these after the last one that counts.
AHEAD = 3
LONGEST_WAIT_S = 30
WINDOW = {"width": 1440, "height": 900}
TIMES = ("group", "first", "sharp")

# In the page. Looks once per frame, and takes the time after that frame was painted.
WATCH = r"""
(() => {
  const view = () => document.querySelector('[data-testid="decide-view"]');
  const group = () => view()?.dataset.group ?? null;
  const isThere = (img) => img !== null && img.complete && img.naturalWidth > 0;
  const isAsked = (url) => performance.getEntriesByName(url, 'resource');
  const sharpOf = (url) => url.replace(/([?&]size=)\d+/, '$11600');
  let from = null, pressed = 0, run = null;

  function look() {
    const large = [...view().querySelectorAll('[data-decide-picture]')].map((tile) => {
      const img = tile.querySelector('img');
      const isVideo = tile.querySelector('[aria-label="Play video"]') !== null;
      if (img === null) return { is: isVideo || tile.querySelector('[role=img], span') ? 'missing' : 'none' };
      if (!isThere(img)) return { is: 'none' };
      if (isVideo || /[?&]size=1600/.test(img.src)) return { is: 'sharp', url: img.src };
      // The large one came and could not be shown: the small one stays.
      const asked = isAsked(sharpOf(img.src)).at(-1);
      const isOver = asked !== undefined && performance.now() - asked.responseEnd > 1000;
      return { is: isOver ? 'missing' : 'small', url: img.src };
    });
    const strip = [...view().querySelectorAll('[data-testid="decide-strip"] > div')].map((tile) => {
      const img = tile.querySelector('img');
      if (isThere(img)) return { is: 'sharp', url: img.src };
      return { is: img === null && tile.querySelector('[role=img]') !== null ? 'missing' : 'none' };
    });
    return [...large, ...strip];
  }

  function requests(tiles, enter) {
    const each = tiles.filter((tile) => tile.url).map((tile) => isAsked(tile.url).at(-1)).filter(Boolean);
    const late = each.filter((one) => one.responseEnd > enter);
    return {
      waited_for: late.length,
      asked_after: late.filter((one) => one.startTime >= enter).length,
      slowest_ms: Math.round(Math.max(0, ...each.map((one) => one.responseEnd - one.startTime))),
      kb: Math.round(each.reduce((sum, one) => sum + one.encodedBodySize, 0) / 1000),
    };
  }

  function frame() {
    if (run !== null && run.sharp === undefined && group() !== from && view() !== null) {
      const tiles = look();
      const isReady = view().querySelector('[data-ready="true"]') !== null;
      const has = (...what) => tiles.some((tile) => what.includes(tile.is));
      const is = {
        group: true,
        first: isReady && tiles.length > 0 && !has('none'),
        sharp: isReady && tiles.length > 0 && !has('none', 'small'),
      };
      const { port1, port2 } = new MessageChannel();
      const now = run;
      port1.onmessage = () => {
        for (const what of Object.keys(is)) {
          if (is[what] && now[what] === undefined) now[what] = performance.now() - pressed;
        }
        if (is.sharp && now.pictures === undefined) {
          now.pictures = tiles.length;
          now.missing = tiles.filter((tile) => tile.is === 'missing').length;
          Object.assign(now, requests(tiles, pressed));
        }
      };
      port2.postMessage(null);
    }
    requestAnimationFrame(frame);
  }

  addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && group() === from) pressed = performance.now();
  }, true);
  performance.setResourceTimingBufferSize(100000);
  window.measure = {
    group,
    // Of one file of the open group.
    path: () => view()?.querySelector('[data-decide-picture]')?.dataset.decidePicture ?? null,
    isDrawn: () => {
      const tiles = view() === null ? [] : look();
      return tiles.length > 0 && !tiles.some((tile) => ['none', 'small'].includes(tile.is));
    },
    start: () => { from = group(); run = {}; },
    result: () => run,
  };
  requestAnimationFrame(frame);
})();
"""


# ---------------------------------------------------------------------------
# In the server process
# ---------------------------------------------------------------------------


def serve(port: int, small_pictures: str) -> None:
    """The real server, which finds the small pictures of the scan. Ends with its caller."""
    from loguru import logger
    import uvicorn

    from app.web.main import create_app
    from infrastructure.image_service import ImageService
    from scanner.thumbnail import THUMBNAIL_SIDE

    logger.remove()  # its lines name the photos
    usual = ImageService._get_image
    seen: Counter[str] = Counter()

    def with_the_pictures_of_the_scan(self, path, side, mtime_ns=None, *more):
        if side == THUMBNAIL_SIDE and mtime_ns is not None:
            own = self.image_disk_cache_path(path, side, mtime_ns)
            if not own.exists():
                theirs = Path(small_pictures) / own.parent.name / own.name
                with contextlib.suppress(OSError):
                    data = theirs.read_bytes()
                    # Two requests can ask for one picture at a time.
                    part = own.with_suffix(f".{threading.get_ident()}.part")
                    part.write_bytes(data)
                    os.replace(part, own)
                seen["small_asked"] += 1
                seen["small_from_the_scan"] += own.exists()
        return usual(self, path, side, mtime_ns, *more)

    ImageService._get_image = with_the_pictures_of_the_scan
    app = create_app()

    async def counted(scope, receive, send) -> None:
        if scope.get("path") != "/measure/seen":
            await app(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": json.dumps(seen).encode()})

    def end_with_the_caller() -> None:
        sys.stdin.read()
        os._exit(0)

    threading.Thread(target=end_with_the_caller, daemon=True).start()
    uvicorn.run(counted, host="127.0.0.1", port=port, log_level="critical")


@contextlib.contextmanager
def running_server(own: Path, small_pictures: Path) -> Iterator[str]:
    # Its settings too: those of the owner can name another folder for the pictures.
    env = {**os.environ, "PHOTO_MANAGER_DATA_DIR": str(own), "PHOTO_MANAGER_HOME": str(own)}
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, __file__, "--serve", str(port), "--small-pictures", str(small_pictures)],
        stdin=subprocess.PIPE, env=env,
    )
    try:
        until = time.monotonic() + 60
        while True:
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            if server.poll() is not None or time.monotonic() > until:
                raise SystemExit("The server did not start.")
            time.sleep(0.1)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.stdin.close()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------


def copy_of(source: Path, target: Path) -> None:
    from infrastructure.list_file import copy_list

    uri = f"{source.resolve().as_uri()}?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as conn:
        copy_list(conn, str(target))


def groups_of(copy: Path) -> dict[str, list[str]]:
    """The files of each group, by its id."""
    with contextlib.closing(sqlite3.connect(copy)) as conn:
        rows = conn.execute("SELECT group_id, source_path FROM migration_manifest WHERE group_id IS NOT NULL")
        found: dict[str, list[str]] = {}
        for group, path in rows:
            found.setdefault(group, []).append(path)
    return found


def without(source: Path, target: Path, groups: list[str]) -> None:
    copy_of(source, target)
    with contextlib.closing(sqlite3.connect(target)) as conn, conn:
        conn.executemany("DELETE FROM migration_manifest WHERE group_id = ?", [(group,) for group in groups])


def wake_the_drives(groups: dict[str, list[str]], used: set[str]) -> None:
    """A drive that sleeps takes seconds for its first photo. That is not what is asked here."""
    from infrastructure.device_key import device_key

    awake: Counter[str] = Counter()
    by_folder = {os.path.dirname(path): path for id_, paths in groups.items() if id_ not in used for path in paths}
    for path in by_folder.values():
        drive = device_key(path)
        if awake[drive] >= 1:
            continue
        with contextlib.suppress(OSError), open(path, "rb") as photo:
            photo.read(1)
            awake[drive] += 1


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


def _a_picture() -> bytes:
    from PIL import Image

    data = io.BytesIO()
    Image.new("RGB", (400, 300), "gray").save(data, "JPEG")
    return data.getvalue()


@contextlib.contextmanager
def open_view(url: str, list_file: Path, *, has_photos: bool) -> Iterator[object]:
    """ "Decide one by one", at its first group, in a browser that has seen nothing before."""
    from qa.web._invariants import open_manifest_via_picker
    from qa.web._pw import PWContext
    from qa.web.testid_constants import DECIDE_VIEW, MAIN_STATUS_DECIDE

    with PWContext(base_url=url) as browser:
        page = browser.new_page()
        page.set_viewport_size(WINDOW)
        page.add_init_script(WATCH)
        if not has_photos:
            made_up = _a_picture()
            page.route("**/api/image?*", lambda route: route.fulfill(body=made_up, content_type="image/jpeg"))
            page.route("**/api/media?*", lambda route: route.abort())
        page.request.patch("/api/settings", data={"updates": {"ui.decide_view.keys_seen": True}})
        page.goto("/")
        open_manifest_via_picker(page, str(list_file), timeout=120_000)
        page.get_by_test_id(MAIN_STATUS_DECIDE).click()
        page.get_by_test_id(DECIDE_VIEW).wait_for(state="visible")
        with contextlib.suppress(Exception):  # the first group does not count
            page.wait_for_function("measure.isDrawn()", timeout=LONGEST_WAIT_S * 1000)
        yield page


def go_through(page, count: int, pause: float) -> list[dict]:
    """Presses Enter ``count`` times. Each answer has the times, and one file of the group."""
    done = []
    for _ in range(count):
        time.sleep(pause)
        before = page.evaluate("measure.start(), measure.group()")
        until = time.monotonic() + LONGEST_WAIT_S
        while page.evaluate("measure.group()") == before:
            if time.monotonic() > until:
                raise SystemExit("Enter did not open the next group.")
            # The app takes the key only when the pictures were there for 0.3 s.
            page.keyboard.press("Enter")
            page.wait_for_timeout(20)
        if page.evaluate("measure.group()") in ("none", None):
            break  # that was the last one
        with contextlib.suppress(Exception):
            page.wait_for_function("measure.result().pictures !== undefined", timeout=LONGEST_WAIT_S * 1000)
        done.append({**page.evaluate("measure.result()"), "path": page.evaluate("measure.path()")})
    return done


# ---------------------------------------------------------------------------
# The result
# ---------------------------------------------------------------------------


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[math.ceil(share * len(values)) - 1]


def summary(run: list[dict]) -> dict:
    whole = [one for one in run if "pictures" in one and not one["missing"]]
    result: dict = {"groups": len(whole), "left_out": len(run) - len(whole)}
    if not whole:
        return result
    for what in TIMES:
        times = [one[what] for one in whole]
        result[what] = {
            "p50_ms": round(statistics.median(times)),
            "p95_ms": round(percentile(times, 0.95)),
            "max_ms": round(max(times)),
            "over_500_ms": sum(time_ > 500 for time_ in times),
        }
    result["all_there_at_enter"] = sum(not one["waited_for"] for one in whole)
    return result


def kinds_of(run: list[dict]) -> dict[str, dict]:
    """The same for the parts of a run that may differ."""
    parts = {
        "network drive": [one for one in run if one["is_network"]],
        "local drive": [one for one in run if not one["is_network"]],
        "up to 4 pictures": [one for one in run if one.get("pictures", 0) <= 4],
        "5 and more": [one for one in run if one.get("pictures", 0) > 4],
    }
    return {name: summary(part) for name, part in parts.items() if part}


def table(runs: dict[str, dict]) -> str:
    lines = [["", "groups", "left out", "there at Enter", *(f"{t} {n}" for t in TIMES for n in ("p50", "p95", "max"))]]
    for name, run in runs.items():
        numbers = [str(run[t][f"{n}_ms"]) if t in run else "-" for t in TIMES for n in ("p50", "p95", "max")]
        lines.append([name, str(run["groups"]), str(run["left_out"]), str(run.get("all_there_at_enter", "-")), *numbers])
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    return "\n".join("  ".join(cell.rjust(width) for cell, width in zip(line, widths, strict=True)) for line in lines)


def measure(source: Path, small_pictures: Path, count: int, pause: float, skip: int, own: Path) -> dict:
    from infrastructure.device_key import is_remote_drive

    whole = own / "whole.sqlite"
    copy_of(source, whole)
    groups = groups_of(whole)
    group_of = {path: group for group, paths in groups.items() for path in paths}

    def told(run: list[dict]) -> list[dict]:
        """Numbers in place of the path."""
        for one in run:
            paths = groups[group_of[one.pop("path")]]
            one["is_network"] = any(is_remote_drive(path) for path in paths)
            one["kinds"] = dict(Counter(os.path.splitext(path)[1].lower() for path in paths))
            for what in TIMES:
                if what in one:
                    one[what] = round(one[what], 1)
        return run

    print("the order of the groups, without photos", flush=True)
    each = count + 1 + AHEAD
    probe = own / "probe.sqlite"
    copy_of(whole, probe)
    with running_server(own / "probe", small_pictures) as url, open_view(url, probe, has_photos=False) as page:
        first = page.evaluate("measure.path()")
        page_only = go_through(page, skip + len(WAYS) * each - 1, 0)
    order = [group_of[path] for path in [first, *(one["path"] for one in page_only)]]
    passed_over, order = order[:skip], order[skip:]
    if len(order) < len(WAYS) * (AHEAD + 2):
        raise SystemExit(f"Too few groups need a look: {len(order)} are left.")
    count = min(count, len(order) // len(WAYS) - 1 - AHEAD)
    parts = {way: order[at :: len(WAYS)] for at, way in enumerate(WAYS)}

    wake_the_drives(groups, {*order, *passed_over})
    runs: dict[str, list[dict]] = {}
    small: Counter[str] = Counter()
    for state in ("new", "known"):
        for way, part in parts.items():
            name = f"{way}, {state}"
            print(name, flush=True)
            mine = own / f"{name}.sqlite"
            without(whole, mine, [*passed_over, *(group for group in order if group not in part)])
            with running_server(own / "app", small_pictures) as url:
                with open_view(url, mine, has_photos=True) as page:
                    runs[name] = told(go_through(page, count, pause if way == "looking" else 0))
                with urllib.request.urlopen(f"{url}/measure/seen") as answer:
                    small.update(json.load(answer))
    runs = {"without photos": told(page_only), **runs}
    return {
        "groups_each": count,
        "pause_s": pause,
        "processors": os.cpu_count(),
        "groups_in_the_list": len(groups),
        "small_pictures_asked": small["small_asked"],
        "small_pictures_from_the_scan": small["small_from_the_scan"],
        "summary": {name: summary(run) for name, run in runs.items()},
        "parts": {name: kinds_of(run) for name, run in runs.items()},
        "runs": runs,
    }


def folder_of_small_pictures() -> Path:
    from infrastructure.app_data import app_data_root
    from infrastructure.settings import load_settings

    usual = str(app_data_root() / "thumbs")
    chosen = load_settings().get("thumbnail_disk_cache_dir", usual)
    return Path(os.path.expandvars(chosen if isinstance(chosen, str) else usual))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", type=Path, help="the list file; it is only read")
    parser.add_argument("--out", type=Path, help="the result, as JSON")
    parser.add_argument("--groups", type=int, default=50, help="groups in each run")
    parser.add_argument("--pause", type=float, default=1.5, help="seconds that a person looks at a group")
    parser.add_argument("--skip", type=int, default=0, help="groups to pass over: those an earlier run has read")
    parser.add_argument("--small-pictures", type=Path, help='the folder "thumbs" of the app, if it is another one')
    parser.add_argument("--serve", type=int, help=argparse.SUPPRESS)
    given = parser.parse_args()
    if given.serve:
        serve(given.serve, str(given.small_pictures))
        return
    if given.list is None or given.out is None:
        parser.error("--list and --out are needed")
    if not given.list.is_file():
        parser.error("--list is no file")
    if not (REPO / "frontend" / "dist" / "index.html").is_file():
        parser.error("the page is not built: npm run build, in the folder frontend")
    try:  # now, for the photos can be read for the first time only once
        given.out.open("a", encoding="utf-8").close()
    except OSError as error:
        parser.error(f"--out cannot be written: {error.strerror}")
    own = Path(tempfile.mkdtemp(prefix="photo-manager-measure-"))
    try:
        small = given.small_pictures or folder_of_small_pictures()
        result = measure(given.list, small, given.groups, given.pause, given.skip, own)
    finally:
        shutil.rmtree(own, ignore_errors=True)
        if own.exists():
            print("The temporary folder could not be removed: photo-manager-measure-* in the temp folder.")
    given.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    lines = {}
    for name, run in result["summary"].items():
        lines[name] = run
        lines.update({f"{name}: {part}": numbers for part, numbers in result["parts"][name].items()})
    print(table(lines))
    print("milliseconds after Enter; each group is in the result")
    print(f"small pictures from the scan: {result['small_pictures_from_the_scan']} of {result['small_pictures_asked']}")


if __name__ == "__main__":
    main()
