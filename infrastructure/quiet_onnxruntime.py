"""The one way to load ``onnxruntime``, which computes the search model.

As it is published it reports to Microsoft: a number for this computer, its system, processor and memory, and the name of the program.
No picture and no sentence, but this app tells nobody anything about its user. The package turns it off when it finds
``ORT_DISABLE_TELEMETRY`` while it is loaded (its Privacy.md); its own function for that comes too late for the first report.
"""
from __future__ import annotations

import os
from types import ModuleType


def onnxruntime() -> ModuleType:
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import onnxruntime as loaded  # pylint: disable=import-outside-toplevel  # only who searches waits for it

    return loaded
