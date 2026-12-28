"""The parallel test run must not lose a test file or a failure."""
from __future__ import annotations

import io
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import run_tests

_REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("workers", [1, 3, 4, 1000])
def test_every_file_is_in_exactly_one_share(workers):
    files = run_tests.test_files()
    shares = run_tests.split(files, workers)

    assert sorted(f for share in shares for f in share) == files
    assert len(shares) <= workers


def test_the_file_list_is_the_one_pytest_collects():
    """A test file that only a plain pytest run finds would never run in CI."""
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-qq", "-o", "addopts=", "tests"],
        cwd=_REPO, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
    )
    collected = {line.split(":")[0].replace("\\", "/") for line in done.stdout.splitlines()
                 if line.startswith("tests")}

    assert collected, done.stdout[-500:] + done.stderr[-500:]
    assert collected <= set(run_tests.test_files())


def test_a_failing_test_in_one_part_fails_the_run(tmp_path, monkeypatch, capfd):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_good.py").write_text("def test_a(): pass\n", encoding="utf-8")
    (tmp_path / "tests" / "test_bad.py").write_text("def test_b(): assert 0\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[tool.coverage.report]\nfail_under = 0\n", encoding="utf-8")
    monkeypatch.setattr(run_tests, "_REPO", tmp_path)

    assert run_tests.main(["--workers", "2"]) == 1
    assert "FAILED: part 1" in capfd.readouterr().out


def test_a_console_that_cannot_show_a_character_still_shows_the_failure(monkeypatch, tmp_path):
    """Catches: the run ends in an error of its own, and nobody sees which test failed."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    assert '照片' == ''\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[tool.coverage.run]\n", encoding="utf-8")
    monkeypatch.setattr(run_tests, "_REPO", tmp_path)
    shown = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(shown, encoding="cp1252"))
    assert run_tests.main(["--workers", "1"]) == 1
    sys.stdout.flush()
    assert b"FAILED tests/test_a.py::test_a" in shown.getvalue()
