"""On Windows numpy must not use threads of its own, see ``app/__init__.py``."""
from __future__ import annotations

import os
import subprocess
import sys

_TWO_AT_ONCE = """
import app
import threading, time
import numpy as np

vectors = np.random.default_rng(1).normal(size=(900, 768))
until = time.monotonic() + 5

def work():
    while time.monotonic() < until:
        np.linalg.eigh(vectors.T @ vectors)

threads = [threading.Thread(target=work) for _ in range(3)]
[one.start() for one in threads]
[one.join() for one in threads]
print("fine")
"""


def test_two_large_calculations_at_once_do_not_end_the_app() -> None:
    """Catches on Windows: the app is gone, or stands still, when a question comes while the photos are got ready."""
    env = {name: value for name, value in os.environ.items() if name != "OPENBLAS_NUM_THREADS"}
    done = subprocess.run([sys.executable, "-c", _TWO_AT_ONCE], env=env, capture_output=True, text=True, timeout=90, check=False)
    assert (done.returncode, done.stdout) == (0, "fine\n"), done.stderr[-2000:]
