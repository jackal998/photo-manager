"""Rest Python's cycle collector while a large list is built."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import gc


@contextmanager
def no_garbage_collection() -> Iterator[None]:
    """Keep Python's cycle collector off for a short burst of new objects.

    Building a large list makes some hundred thousand objects that all stay, and the
    collector would walk them again and again: 0.2 s of 1 s for 25,000 files.
    """
    was_on = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_on:
            gc.enable()
