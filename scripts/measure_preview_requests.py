"""Do the pictures of the page need a queue per drive? Measures it on real photos (#887).

    python scripts/measure_preview_requests.py --folder "<a folder of photos on the NAS>" --out result.json

Starts the real server and asks it for pictures as the page does:

* clicking: 30 photos one after the other, 150 ms apart. When the next one is asked for, the
  request before it is dropped by closing its connection. The user stays on the last photo.
  Once with each size the page uses: 512, 1600 and 0 (the whole picture).
* grid: 30 small pictures at once, six at a time as a browser does.

Each is done with the server as it is ("now"), and with at most one photo read per drive at a
time, where a request that was dropped while it waited reads nothing ("one"). Only this script
has that queue; the app does not.

Every photo is read only once, because Windows and the NAS remember what was read. So a full
measurement takes 2,400 photos (10 rounds), and the folders below the given one count as well.
With fewer photos there are fewer rounds. To measure again, pass over the photos already read
with ``--skip``.

It only reads the photos. It writes its result, and a temporary folder that it removes again.
The result and what it prints hold numbers only, no names and no paths. A round in which a
picture could not be shown, because its photo is damaged say, does not count.

What the server reads is counted inside it, at each read. Videos and raw photos are left out:
ffmpeg and LibRaw read these themselves, where it cannot be seen.
"""
from __future__ import annotations

import argparse
import contextlib
import http.client
import io
import json
import math
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import quote, urlencode

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scanner.media import SKIP_DIRECTORIES  # noqa: E402

# As in the page: SMALL and LARGE in frontend/src/components/simple/Pictures.tsx, 0 for the
# whole picture. The last one is the grid.
TASKS = (("click", 512), ("click", 1600), ("click", 0), ("grid", 512))
WAYS = ("now", "one")
PHOTOS = {".jpg", ".jpeg", ".heic", ".heif"}
# The server refuses to send a larger one whole.
LARGEST_BYTES = 40 * 1024 * 1024
BROWSER_CONNECTIONS = 6
TIMEOUT_S = 120

# When "one" is better: by this much in the middle round, and in this share of the rounds.
BETTER_MS = 200
BETTER_SHARE = 0.25
BETTER_ROUNDS = 0.75
ROUNDS_FOR_AN_ANSWER = 8


# ---------------------------------------------------------------------------
# In the server process
# ---------------------------------------------------------------------------


class Asked:
    """One request for a picture."""

    def __init__(self, cycle: object) -> None:
        self._cycle = cycle

    @property
    def is_dropped(self) -> bool:
        return self._cycle.disconnected  # uvicorn sets it when the connection closes


_asked: ContextVar[Asked | None] = ContextVar("asked", default=None)


class Counts:
    """What the server did since ``start``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests = self.photos_open = 0
        self.start(one_at_a_time=False)

    def start(self, *, one_at_a_time: bool) -> None:
        self.one_at_a_time = one_at_a_time
        self.seen: Counter[str] = Counter()

    @contextlib.contextmanager
    def one_more(self, what: str) -> Iterator[None]:
        with self._lock:
            now = getattr(self, what) + 1
            setattr(self, what, now)
            self.seen[f"{what}_at_once"] = max(self.seen[f"{what}_at_once"], now)
        try:
            yield
        finally:
            with self._lock:
                setattr(self, what, getattr(self, what) - 1)

    def add(self, what: str, number: int) -> None:
        with self._lock:
            self.seen[what] += number


class CountedFile(io.FileIO):
    """A photo that counts what is read of it. ``at_close`` ends with it."""

    def __init__(self, path: str, asked: Asked, counts: Counts) -> None:
        super().__init__(path, "rb")
        self._asked, self._counts = asked, counts
        self.at_close = contextlib.ExitStack()

    def _counted(self, was_dropped: bool, size: int) -> None:
        self._counts.add("bytes_read", size)
        if was_dropped:
            self._counts.add("bytes_after_drop", size)
        elif self._asked.is_dropped:
            self._counts.add("bytes_while_dropped", size)

    def readinto(self, buffer) -> int:
        was_dropped = self._asked.is_dropped
        size = super().readinto(buffer)
        self._counted(was_dropped, size)
        return size

    def readall(self) -> bytes:
        was_dropped = self._asked.is_dropped
        data = super().readall()
        self._counted(was_dropped, len(data))
        return data

    def close(self) -> None:
        try:
            super().close()
        finally:
            self.at_close.close()


def serve(port: int, folder: str) -> None:
    """The real server, with its reads counted. Ends when the caller closes its input."""
    import builtins

    import uvicorn
    from loguru import logger

    from app.web.main import create_app
    from infrastructure.device_key import device_key
    from infrastructure.image_service import NoLongerWanted

    logger.remove()  # its lines name the photos
    root = Path(folder).resolve()
    counts = Counts()
    turns: dict[str, threading.Semaphore] = {}
    first = threading.Lock()
    usual_open = io.open

    @contextlib.contextmanager
    def turn(path: str, asked: Asked) -> Iterator[None]:
        with first:
            place = turns.setdefault(device_key(path), threading.Semaphore(1))
        while not place.acquire(timeout=0.02):
            if asked.is_dropped:
                raise NoLongerWanted
        try:
            if asked.is_dropped:
                raise NoLongerWanted
            yield
        finally:
            place.release()

    def counting_open(file, mode="r", *more, **named):
        asked = _asked.get()
        if asked is None or mode != "rb" or not isinstance(file, (str, os.PathLike)):
            return usual_open(file, mode, *more, **named)
        path = os.fspath(file)
        if not Path(path).is_relative_to(root):
            return usual_open(file, mode, *more, **named)
        with contextlib.ExitStack() as held:
            if counts.one_at_a_time:
                held.enter_context(turn(path, asked))
            held.enter_context(counts.one_more("photos_open"))
            photo = CountedFile(path, asked, counts)
            photo.at_close = held.pop_all()
            return io.BufferedReader(photo)

    # Pillow opens a JPEG with the one, pathlib reads a HEIC with the other.
    builtins.open = io.open = counting_open

    app = create_app(frontend_dist=REPO / "no such folder")

    @app.get("/measure/start")
    async def start(way: str) -> None:
        app.state.allowed_roots = [root]
        counts.start(one_at_a_time=way == "one")

    @app.get("/measure/end")
    def end() -> dict[str, int]:
        while counts.requests:  # what nobody waits for is still being read
            time.sleep(0.02)
        return dict(counts.seen)

    async def counted(scope, receive, send) -> None:
        if scope.get("path") != "/api/image":
            await app(scope, receive, send)
            return
        asked = Asked(receive.__self__)
        _asked.set(asked)
        with counts.one_more("requests"):
            await app(scope, receive, send)
        counts.add("dropped", asked.is_dropped)

    def end_with_the_caller() -> None:
        sys.stdin.read()
        os._exit(0)

    threading.Thread(target=end_with_the_caller, daemon=True).start()
    uvicorn.run(counted, host="127.0.0.1", port=port, log_level="critical")


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


def find_photos(folder: Path, wanted: int) -> list[tuple[str, int]]:
    """Path and size of the first ``wanted`` photos."""
    found: list[tuple[str, int]] = []
    for here, folders, _ in os.walk(folder):
        folders[:] = sorted(name for name in folders if name.lower() not in SKIP_DIRECTORIES)
        with os.scandir(here) as entries:
            photos = [
                (entry.path, entry.stat().st_size)
                for entry in entries
                if os.path.splitext(entry.name)[1].lower() in PHOTOS and entry.is_file()
            ]
        found += sorted(photo for photo in photos if 0 < photo[1] <= LARGEST_BYTES)
        if len(found) >= wanted:
            break
    return found[:wanted]


class Page:
    def __init__(self, port: int, no_picture: bytes) -> None:
        self._port = port
        self._no_picture = no_picture

    def connect(self) -> http.client.HTTPConnection:
        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=TIMEOUT_S)
        connection.connect()
        return connection

    def ask(self, path: str, **query: object) -> dict | None:
        with contextlib.closing(self.connect()) as connection:
            connection.request("GET", f"{path}?{urlencode(query)}")
            return json.loads(connection.getresponse().read())

    def picture(self, connection: http.client.HTTPConnection, photo: str, size: int) -> bool:
        connection.request("GET", f"/api/image?path={quote(photo)}&size={size}")
        answer = connection.getresponse()
        data = answer.read()
        return answer.status == 200 and data != self._no_picture

    def click(self, photos: list[str], size: int, pause: float) -> tuple[list[float], int]:
        """Milliseconds until the last picture is there, and how many could not be shown."""

        def read(connection: http.client.HTTPConnection, photo: str) -> bool:
            with contextlib.closing(connection):
                try:
                    return self.picture(connection, photo, size)
                except (OSError, http.client.HTTPException):
                    return False  # dropped

        before: socket.socket | None = None
        with ThreadPoolExecutor(len(photos)) as threads:
            for photo in photos:
                if before is not None:
                    time.sleep(pause)
                    with contextlib.suppress(OSError):  # the picture was there already
                        before.shutdown(socket.SHUT_RDWR)
                started = time.perf_counter()
                connection = self.connect()
                before = connection.sock
                shown = threads.submit(read, connection, photo)
            is_shown = shown.result()
            took = (time.perf_counter() - started) * 1000
        return [round(took, 1)], int(not is_shown)

    def grid(self, photos: list[str], size: int) -> tuple[list[float], int]:
        """Milliseconds until each picture is there, and how many could not be shown."""
        left = iter(photos)
        next_one = threading.Lock()
        started = time.perf_counter()

        def connection_of_the_browser() -> list[tuple[float, bool]]:
            done = []
            with contextlib.closing(self.connect()) as connection:
                while True:
                    with next_one:
                        photo = next(left, None)
                    if photo is None:
                        return done
                    is_shown = self.picture(connection, photo, size)
                    done.append((round((time.perf_counter() - started) * 1000, 1), is_shown))

        with ThreadPoolExecutor(BROWSER_CONNECTIONS) as threads:
            running = [threads.submit(connection_of_the_browser) for _ in range(BROWSER_CONNECTIONS)]
            done = [one for each in running for one in each.result()]
        return [took for took, _ in done], sum(not is_shown for _, is_shown in done)


@contextlib.contextmanager
def running_server(folder: Path) -> Iterator[Page]:
    own = tempfile.mkdtemp(prefix="photo-manager-measure-")
    # Its settings too: those of the owner can name another folder for the small pictures.
    os.environ["PHOTO_MANAGER_DATA_DIR"] = os.environ["PHOTO_MANAGER_HOME"] = own
    from infrastructure.image_service import _PLACEHOLDER_JPEG

    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, __file__, "--folder", str(folder), "--serve", str(port)], stdin=subprocess.PIPE
    )
    try:
        page = Page(port, _PLACEHOLDER_JPEG)
        until = time.monotonic() + 60
        while True:
            with contextlib.suppress(OSError):
                page.connect().close()
                break
            if server.poll() is not None or time.monotonic() > until:
                raise SystemExit("The server did not start.")
            time.sleep(0.1)
        yield page
    finally:
        server.stdin.close()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        shutil.rmtree(own, ignore_errors=True)
        if os.path.exists(own):
            print("The temporary folder could not be removed: photo-manager-measure-* in the temp folder.")


# ---------------------------------------------------------------------------
# The result
# ---------------------------------------------------------------------------


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[math.ceil(share * len(values)) - 1]


def summary(runs: list[dict]) -> dict:
    times = [took for run in runs for took in run["ms"]]
    server = [run["server"] for run in runs]

    def mb(what: str) -> float:
        return round(sum(one.get(what, 0) for one in server) / 1e6, 1)

    return {
        "pictures": len(times),
        "p50_ms": round(statistics.median(times)),
        "p95_ms": round(percentile(times, 0.95)),
        "max_ms": round(max(times)),
        "requests_at_once": max(one["requests_at_once"] for one in server),
        "photos_read_at_once": max(one["photos_open_at_once"] for one in server),
        "requests_dropped": sum(one.get("dropped", 0) for one in server),
        "mb_read": mb("bytes_read"),
        # Reads that began after the drop, and the ones that were under way then.
        "mb_read_after_drop": mb("bytes_after_drop"),
        "mb_under_way_at_drop": mb("bytes_while_dropped"),
    }


def is_better(now: list[dict], one: list[dict]) -> bool:
    """Whether the queue shows the pictures clearly sooner. By the middle one of each round."""
    before, after = ([statistics.median(run["ms"]) for run in runs] for runs in (now, one))
    gain = statistics.median(before) - statistics.median(after)
    rounds = sum(a < b for a, b in zip(after, before, strict=True)) / len(before)
    enough = max(BETTER_MS, BETTER_SHARE * statistics.median(before))
    return gain >= enough and rounds >= BETTER_ROUNDS


def rounds_that_count(runs: dict[str, dict[str, list[dict]]], rounds: int) -> list[int]:
    """Those in which every picture was shown."""
    every = [each for ways in runs.values() for each in ways.values()]
    return [number for number in range(rounds) if not any(each[number]["not_shown"] for each in every)]


def answer(runs: dict[str, dict[str, list[dict]]]) -> str:
    if min(len(ways["now"]) for ways in runs.values()) < ROUNDS_FOR_AN_ANSWER:
        return f"no answer: it takes {ROUNDS_FOR_AN_ANSWER} rounds in which every picture was shown"
    better = [task for task, ways in runs.items() if is_better(ways["now"], ways["one"])]
    return f"build a coordinator, for: {', '.join(better)}" if better else "close the issue"


def table(result: dict) -> str:
    columns = (
        "p50_ms", "p95_ms", "max_ms", "requests_at_once", "photos_read_at_once",
        "mb_read", "mb_read_after_drop", "mb_under_way_at_drop",
    )
    lines = [["", "", *(name.replace("_", " ") for name in columns)]]
    for task, ways in result["tasks"].items():
        lines += [[task, way, *(str(numbers[name]) for name in columns)] for way, numbers in ways.items()]
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    return "\n".join("  ".join(cell.rjust(width) for cell, width in zip(line, widths, strict=True)) for line in lines)


def measure(folder: Path, photos_each: int, rounds: int, skip: int, pause_ms: int) -> dict:
    from infrastructure.device_key import is_remote_drive

    # Two runs that are compared take turns with the photos, so both get the same kind.
    pair = photos_each * len(WAYS)
    photos = find_photos(folder, skip + pair * len(TASKS) * rounds)[skip:]
    rounds = len(photos) // (pair * len(TASKS))
    if not rounds:
        raise SystemExit(f"One round takes {pair * len(TASKS)} photos; found {len(photos)}.")
    photos = photos[: rounds * pair * len(TASKS)]
    left = iter(photos)
    runs: dict[str, dict[str, list[dict]]] = {
        f"{task} {size}": {way: [] for way in WAYS} for task, size in TASKS
    }
    with running_server(folder) as page:
        for number in range(rounds):
            print(f"round {number + 1} of {rounds}", flush=True)
            for task, size in TASKS:
                both = [next(left)[0] for _ in range(pair)]
                # The first of the two can find a drive that slept, so they take turns there too.
                for is_second, way in enumerate(WAYS if number % 2 else reversed(WAYS)):
                    # Not every second one: a camera can store each photo as HEIC and as JPEG.
                    own = [photo for at, photo in enumerate(both) if (at % 4 in (1, 2)) == is_second]
                    page.ask("/measure/start", way=way)
                    if task == "click":
                        ms, not_shown = page.click(own, size, pause_ms / 1000)
                    else:
                        ms, not_shown = page.grid(own, size)
                    server = page.ask("/measure/end")
                    if not server.get("bytes_read"):
                        raise SystemExit("The reads of the server were not seen, so nothing can be said.")
                    runs[f"{task} {size}"][way].append({"ms": ms, "not_shown": not_shown, "server": server})
    good = rounds_that_count(runs, rounds)
    counted = {task: {way: [each[at] for at in good] for way, each in ways.items()} for task, ways in runs.items()}
    return {
        "rounds": rounds,
        "rounds_left_out": rounds - len(good),
        "photos_each": photos_each,
        "pause_ms": pause_ms,
        "photos": len(photos),
        "photos_heic": sum(path.lower().endswith((".heic", ".heif")) for path, _ in photos),
        "mean_photo_mb": round(statistics.mean(size for _, size in photos) / 1e6, 2),
        "is_network_drive": is_remote_drive(folder),
        "processors": os.cpu_count(),
        "tasks": {
            task: {way: summary(each) for way, each in ways.items()} for task, ways in counted.items() if good
        },
        "answer": answer(counted),
        "runs": runs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="the result, as JSON")
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--photos", type=int, default=30, help="photos to click through, and in a grid")
    parser.add_argument("--pause", type=int, default=150, help="milliseconds between two clicks")
    parser.add_argument("--skip", type=int, default=0, help="photos to pass over: those an earlier run has read")
    parser.add_argument("--serve", type=int, help=argparse.SUPPRESS)
    given = parser.parse_args()
    if given.serve:
        serve(given.serve, str(given.folder))
        return
    if given.out is None:
        parser.error("--out is missing")
    try:  # now, for the photos can be read only once
        given.out.open("a", encoding="utf-8").close()
    except OSError as error:
        parser.error(f"--out cannot be written: {error.strerror}")
    result = measure(given.folder, given.photos, given.rounds, given.skip, given.pause)
    print(table(result))
    if result["rounds_left_out"]:
        print(f"{result['rounds_left_out']} of {result['rounds']} rounds do not count: a picture in them was not shown")
    print(result["answer"], flush=True)
    given.out.write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
