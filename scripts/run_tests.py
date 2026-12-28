"""Run the unit tests in several processes at once, with one coverage result.

    python scripts/run_tests.py                # every file in tests/, 4 processes
    python scripts/run_tests.py --workers 2

Each process runs a fixed share of the test files with its own coverage data and
its own temp folder. The data is then combined into the same ``.coverage`` and
``coverage.json`` that a plain ``python -m pytest`` writes, and the global floor
of pyproject.toml is checked on the combined numbers. Only pytest and coverage
are used, both already installed for a plain run.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

_REPO = Path(__file__).resolve().parents[1]
# pytest's own exit code for "no test was collected".
_NO_TESTS = 5


def test_files() -> list[str]:
    """Every test file below tests/, in a stable order."""
    return sorted(p.relative_to(_REPO).as_posix() for p in (_REPO / "tests").rglob("test_*.py"))


def split(files: list[str], workers: int) -> list[list[str]]:
    """Deal *files* out to at most *workers* shares."""
    return [share for i in range(workers) if (share := files[i::workers])]


def _run_share(number: int, files: list[str], root: Path) -> int:
    home = root / f"w{number}"
    home.mkdir()
    started = time.monotonic()
    done = subprocess.run(
        [
            sys.executable, "-m", "pytest", *files,
            # In place of the project's addopts: the report, coverage.json and the
            # floor are for all shares together, see main().
            "-o", "addopts=", "-q", "--cov=.", "--cov-config=pyproject.toml",
            "--cov-report=", "--cov-fail-under=0", "-p", "no:cacheprovider",
            f"--basetemp={home / 't'}",
        ],
        cwd=_REPO,
        env={**os.environ, "COVERAGE_FILE": str(root / f".coverage.{number}")},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", check=False,
    )
    print(
        f"=== part {number}: {len(files)} files, {time.monotonic() - started:.0f} s, "
        f"exit {done.returncode}\n{done.stdout}", flush=True,
    )
    return 0 if done.returncode == _NO_TESTS else done.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the unit tests in several processes.")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    # The console of Windows cannot show every character of a test's message.
    sys.stdout.reconfigure(errors="replace")

    shares = split(test_files(), args.workers)
    with tempfile.TemporaryDirectory(prefix="pm-tests-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        with ThreadPoolExecutor(len(shares)) as pool:
            codes = list(pool.map(lambda job: _run_share(job[0], job[1], root), enumerate(shares, 1)))
        failed = [f"part {n}" for n, code in enumerate(codes, 1) if code != 0]
        for step in (["combine", str(root)], ["json", "--fail-under=0", "-q"], ["report", "-m"]):
            code = subprocess.run(
                [sys.executable, "-m", "coverage", *step], cwd=_REPO, check=False,
                env={**os.environ, "COVERAGE_FILE": str(_REPO / ".coverage")},
            ).returncode
            if code != 0:
                failed.append(f"coverage {step[0]}")
    print(f"FAILED: {', '.join(failed)}" if failed else "all parts passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
