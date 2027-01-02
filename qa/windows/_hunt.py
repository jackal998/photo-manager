"""TEMPORARY, never to be merged: the case ``pulled`` again and again, waiting longer than the check does."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from qa.windows import rare_deletes as rd

LONG = 240.0
rd._PULLED_RUN_S = LONG
_wait, _popen = rd._wait, subprocess.Popen
rd._wait = lambda page, is_so, seconds: _wait(page, is_so, LONG)


def popen(command, *args, **more):
    return _popen(["qa.windows._hunt_serve" if one == "qa.web.serve" else one for one in command], *args, **more)


if __name__ == "__main__":
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    out, minutes = Path(sys.argv[1]), float(sys.argv[2])
    end, turn, hits = time.monotonic() + minutes * 60, 0, 0
    while time.monotonic() < end:
        turn += 1
        root = out / f"{turn:03}"
        subprocess.Popen = popen
        notes: list[str] = []
        started = time.monotonic()
        problems = rd.run("pulled", "execute", root / "pulled_execute", notes)
        subprocess.Popen = _popen
        log = (root / "pulled_execute" / "server.log").read_text(encoding="utf-8", errors="replace")
        is_hit = "HUNT stuck" in log or "Windows asks about" in log
        hits += is_hit
        print(f"TURN {turn} {time.monotonic() - started:.0f} s hit={is_hit} {notes} {[p.strip().splitlines()[-1][:200] for p in problems]}", flush=True)
        if is_hit:
            plain = re.sub(r"\x1b\[[0-9;]*m", "", log)
            kept = [line for line in plain[plain.index("/api/execute/question"):].splitlines() if "/api/health" not in line]
            print("\n".join(kept)[:40_000], flush=True)
        shutil.rmtree(root, ignore_errors=True)
    print(f"TOTAL turns={turn} hits={hits}")
