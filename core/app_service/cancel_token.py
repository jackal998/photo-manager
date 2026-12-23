"""Cooperative cancellation token for the scan pipeline."""

from __future__ import annotations

import multiprocessing
import threading


class _CancelToken:
    """Cooperative cancellation flag wrapping threading.Event so it works
    across plain (non-Qt) threads.  Replaces the dual
    isInterruptionRequested()/cancel_flag scheme in ScanWorker.
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def request(self) -> None:
        self._event.set()

    def is_set(self) -> bool:
        return self._event.is_set()

    def __call__(self) -> bool:
        return self._event.is_set()


class _SharedCancelFlag:
    """Cancel flag for worker processes, handed over when they start.

    Shared memory without a lock: ``multiprocessing.Event`` locks on every
    read, so a worker killed inside ``is_set()`` would leave ``set()`` waiting
    forever."""

    def __init__(self) -> None:
        self._value = multiprocessing.RawValue("b", 0)

    def set(self) -> None:
        self._value.value = 1

    def is_set(self) -> bool:
        return self._value.value != 0
