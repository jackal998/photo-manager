"""Waiting for the work that the app does in the background."""
from __future__ import annotations

from collections.abc import Callable
import time


def until(is_so: Callable[[], object], tell: Callable[[], object] = lambda: "it did not come to that") -> None:
    """The limit only ends a test that hangs. On Windows this work has the lowest priority, so while other
    tests keep every core busy, what takes half a second alone can take more than twenty."""
    end = time.monotonic() + 120
    while not is_so():
        assert time.monotonic() < end, tell()
        time.sleep(0.01)
