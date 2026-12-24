"""Run the web scenario batch on several servers at once.

    python -m qa.web._parallel                      # every scenario, 3 servers
    python -m qa.web._parallel --workers 2 s01_happy_path s14_action_by_regex

Each worker has its own server on a free port, its own settings and app data,
and its own temp folder, and runs ``qa.web._batch`` over its share one scenario
at a time. Nothing is shared with the owner's profile, and everything a worker
wrote is removed at the end. Needs ``frontend/dist`` and ``qa/sandbox``.

The shares are fixed, not handed out as workers become free: scenarios on one
server share its settings, so a run that fails must be repeatable.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from qa.scenario_ids import ALL_SCENARIOS

_REPO = Path(__file__).resolve().parents[2]
_START_TIMEOUT_S = 60.0

# Scenarios that must stay on one server, in this order.
KEEP_TOGETHER = (
    # Both build the same folder of 6,000 files.
    ("s03_cancel_scan", "s63_late_cancel_and_main_window_guard"),
    # The second reads the settings the first one saved.
    ("s23a_set_settings", "s23b_verify_settings"),
)


def split(names: list[str], workers: int) -> list[list[str]]:
    """Deal *names* out to at most *workers* shares, keeping their order."""
    units: list[list[str]] = []
    unit_of: dict[tuple[str, ...], list[str]] = {}
    for name in names:
        group = next((g for g in KEEP_TOGETHER if name in g), (name,))
        if group in unit_of:
            unit_of[group].append(name)
        else:
            unit_of[group] = [name]
            units.append(unit_of[group])
    shares = [units[i::workers] for i in range(workers)]
    return [[name for unit in share for name in unit] for share in shares if share]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_until_up(url: str, server: subprocess.Popen) -> None:
    deadline = time.monotonic() + _START_TIMEOUT_S
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"the server stopped at once (exit {server.returncode})")
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=2):  # noqa: S310
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"the server was not up within {_START_TIMEOUT_S:.0f} s")


def _run_share(number: int, names: list[str], root: Path) -> int:
    """Run one share on its own server; return the batch's exit code."""
    home = root / f"w{number}"
    for sub in ("home", "data", "tmp"):
        (home / sub).mkdir(parents=True)
    tmp = str(home / "tmp")
    env = {
        **os.environ,
        "PHOTO_MANAGER_HOME": str(home / "home"),
        "PHOTO_MANAGER_DATA_DIR": str(home / "data"),
        "TMPDIR": tmp,
        "TEMP": tmp,
        "TMP": tmp,
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    started = time.monotonic()
    log_path = home / "server.log"
    with log_path.open("wb") as log:
        server = subprocess.Popen(
            [sys.executable, "-m", "qa.web.serve", "--port", str(port)],
            cwd=_REPO, env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            _wait_until_up(url, server)
            batch = subprocess.Popen(
                [sys.executable, "-m", "qa.web._batch", "--base-url", url, *names],
                cwd=_REPO, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace",
            )
            assert batch.stdout is not None
            for line in batch.stdout:
                seconds = time.monotonic() - started
                print(f"[{number} {seconds:3.0f}s] {line}", end="", flush=True)
            code = batch.wait()
        except RuntimeError as exc:
            print(f"[{number}] ERROR: {exc}", flush=True)
            code = 1
        finally:
            server.terminate()
            server.wait(timeout=30)
    if code != 0:
        tail = log_path.read_text("utf-8", errors="replace").splitlines()[-40:]
        print("\n".join(f"[{number}] server: {line}" for line in tail), flush=True)
    print(
        f"[{number}] {len(names)} scenarios in {time.monotonic() - started:.0f} s, "
        f"exit {code}", flush=True,
    )
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the web scenarios on several servers at once.")
    parser.add_argument("names", nargs="*", help="scenario names (default: all)")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    unknown = sorted(set(args.names) - set(ALL_SCENARIOS))
    if unknown:
        parser.error(f"unknown scenarios: {', '.join(unknown)}")

    shares = split(args.names or list(ALL_SCENARIOS), args.workers)
    with tempfile.TemporaryDirectory(
        prefix="photo-manager-qa-", ignore_cleanup_errors=True
    ) as root, ThreadPoolExecutor(len(shares)) as pool:
        codes = list(pool.map(
            lambda job: _run_share(job[0], job[1], Path(root)),
            enumerate(shares, 1),
        ))
    failed = [str(n) for n, code in enumerate(codes, 1) if code != 0]
    print(f"workers failed: {', '.join(failed)}" if failed else "all workers passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
