"""Can this drive tell that a file changed when its size and date did not? (one-off, reads only)

    python scripts/probe_unchanged.py FOLDER [FOLDER ...]            # looks at up to 3,000 files each
    python scripts/probe_unchanged.py --write TESTFOLDER [...]       # makes one small file of its own there

Prints numbers only, no names. Nothing in FOLDER is changed. With --write it makes, changes and
removes one new file of its own in the folder that is named.
"""
from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanner.file_stamp import stamp_of, stamp_of_open  # noqa: E402

KINDS = {".jpg", ".jpeg", ".heic", ".png", ".dng", ".mov", ".mp4"}


def _some(root: Path, most: int) -> list[Path]:
    found: list[Path] = []
    for folder, _, names in os.walk(root):
        found += [Path(folder, name) for name in names if Path(name).suffix.lower() in KINDS]
        if len(found) >= most:
            break
    return found[:most]


def _one(path: Path) -> object:
    try:
        return stamp_of(path)
    except OSError as error:
        return type(error).__name__


def look(root: Path) -> None:
    paths = _some(root, 3000)
    start = time.perf_counter()
    with ThreadPoolExecutor(8) as pool:
        first = list(pool.map(_one, paths))
    took = time.perf_counter() - start
    second = [_one(path) for path in paths[:300]]
    opened = []
    for path in paths[:100]:
        with path.open("rb") as handle:
            opened.append(stamp_of_open(handle.fileno()))
            handle.read(4096)
    third = [_one(path) for path in paths[:300]]
    stamps = [one for one in first if isinstance(one, tuple)]
    print(f"files {len(paths)}, with a stamp {len(stamps)}, without a change time {first.count(None)}, "
          f"errors {len(paths) - len(stamps) - first.count(None)}")
    print(f"  {took:.2f} s with 8 at a time")
    print(f"  the same when asked again: {sum(a == b for a, b in zip(first, second, strict=False))} of {len(second)};"
          f" while open: {sum(a == b for a, b in zip(first, opened, strict=False))} of {len(opened)};"
          f" after reading: {sum(a == b for a, b in zip(first, third, strict=False))} of {len(third)}")
    apart = [s.changed / 1e7 - 11644473600 - s.mtime_ns / 1e9 for s in stamps] if os.name == "nt" else []
    print(f"  change time later than the date by more than 2 s: {sum(x > 2 for x in apart)},"
          f" within 2 s: {sum(abs(x) <= 2 for x in apart)}, earlier: {sum(x < -2 for x in apart)}")
    changed = [s.changed for s in stamps]
    print(f"  different change times: {len(set(changed))}; no file number: {sum(not s.number for s in stamps)}")


def write(folder: Path) -> None:
    path = folder / f"photo-manager-probe-{os.getpid()}.bin"
    with path.open("xb") as handle:
        handle.write(b"a" * 200_000)
    try:
        time.sleep(3)
        before, seen = stamp_of(path), os.stat(path)
        with path.open("r+b") as handle:
            handle.seek(1000)
            handle.write(b"b")
        os.utime(path, ns=(seen.st_atime_ns, seen.st_mtime_ns))
        at_once = stamp_of(path)
        time.sleep(12)
        later = stamp_of(path)
        print(f"has a change time: {before is not None}")
        if before and at_once and later:
            print(f"  size and date as before: {before[:2] == at_once[:2]}; noticed at once: "
                  f"{before.changed != at_once.changed}, after 12 s: {before.changed != later.changed}")
    finally:
        path.unlink()


if __name__ == "__main__":
    is_write = sys.argv[1:2] == ["--write"]
    for number, name in enumerate(sys.argv[2 if is_write else 1:], 1):
        print(f"folder {number}")
        (write if is_write else look)(Path(name))
