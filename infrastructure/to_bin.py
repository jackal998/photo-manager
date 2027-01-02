"""Send one file to the Recycle Bin of Windows, and only there.

Windows deletes a file for good, without a word, where it has no bin for it: on a network
place, a SUBST drive, a disk whose bin is turned off, behind a link to a NAS, or when the
path has more than 259 characters. But it says so right before it deletes, and here the
file then stays. The app asks about the bins beforehand too (``deleted_places``); this also
holds where that is wrong. One case Windows does not announce: a file larger than the whole
bin is gone, and only afterwards it tells that nothing lies in the bin.

Without Windows, ``send2trash`` does the work.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
import sys
from threading import Event, Thread

from loguru import logger

if sys.platform == "win32":
    # At the top, so that a package without them fails at once and not at the first delete.
    import pythoncom
    import pywintypes
    import win32api
    import win32con
    import win32gui
    from win32com.server.exception import COMException
    from win32com.server.policy import DesignatedWrapPolicy
    from win32com.shell import shell, shellcon
    import winerror

    # Of Windows 8, not in shellcon: undo in the Explorer, and to the bin where there is one.
    _FOFX_ADDUNDORECORD = 0x20000000
    _FOFX_RECYCLEONDELETE = 0x00080000
    _HOW = (
        shellcon.FOF_NOCONFIRMATION
        | shellcon.FOF_NOERRORUI
        | shellcon.FOF_SILENT
        | shellcon.FOFX_EARLYFAILURE
        | _FOFX_ADDUNDORECORD
        | _FOFX_RECYCLEONDELETE
    )

    # TDM_CLICK_BUTTON of commctrl.h, not in win32con: presses a button of a question of Windows.
    _PRESS = win32con.WM_USER + 102
    _LOOK_FOR_A_QUESTION_S = 0.2

    @contextmanager
    def _no_to_every_question(path: str) -> Iterator[None]:
        """Windows can ask something in a window of its own, although ``_HOW`` says not to, and
        then waits for an answer without end. So it does when a disk is pulled out in this moment."""
        thread, is_over = win32api.GetCurrentThreadId(), Event()

        def answer(window: int, _: object) -> bool:
            if win32gui.GetClassName(window) == "#32770" and win32gui.IsWindowVisible(window):
                logger.warning("Windows asks about {}: {!r}. The answer is no", path, win32gui.GetWindowText(window))
                win32gui.PostMessage(window, _PRESS, win32con.IDNO, 0)
            return True

        def look() -> None:
            while not is_over.wait(_LOOK_FOR_A_QUESTION_S):
                try:
                    win32gui.EnumThreadWindows(thread, answer, None)
                except pywintypes.error:  # the window went meanwhile
                    continue

        looker = Thread(target=look, daemon=True)
        looker.start()
        try:
            yield
        finally:
            is_over.set()
            looker.join()

    class _Watcher(DesignatedWrapPolicy):
        """What Windows tells while it deletes. ``place``: the file in the bin, None when it is
        gone for good."""

        _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
        _public_methods_ = [
            "StartOperations", "FinishOperations", "PreRenameItem", "PostRenameItem", "PreMoveItem",
            "PostMoveItem", "PreCopyItem", "PostCopyItem", "PreDeleteItem", "PostDeleteItem",
            "PreNewItem", "PostNewItem", "UpdateProgress", "ResetTimer", "PauseTimer", "ResumeTimer",
        ]  # fmt: skip

        def __init__(self, may_be_for_good: bool) -> None:
            self._wrap_(self)
            self._may_be_for_good = may_be_for_good
            self.is_refused = False
            self.has_failed = False
            self.place: str | None = None

        def PreDeleteItem(self, flags: int, item: object) -> None:
            if not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE and not self._may_be_for_good:
                self.is_refused = True
                raise COMException("no bin", scode=winerror.E_ABORT)

        def PostDeleteItem(self, flags: int, item: object, result: int, in_bin: object) -> None:
            self.has_failed = bool(result & 0x80000000)
            if in_bin:
                self.place = in_bin.GetDisplayName(shellcon.SHGDN_FORPARSING)


def _as_the_shell_takes_it(path: str) -> str:
    """A full path without the prefix for long ones, which the Explorer does not know."""
    if path.startswith("\\\\?\\UNC\\"):
        path = "\\\\" + path[8:]
    elif path.startswith("\\\\?\\"):
        path = path[4:]
    return os.path.abspath(path)


# FILE_ATTRIBUTE_OFFLINE, _RECALL_ON_OPEN and _RECALL_ON_DATA_ACCESS.
_ONLY_ONLINE = 0x1000 | 0x40000 | 0x400000


def is_only_online(path: str) -> bool:
    """OneDrive and the like: what is on the disk is only the name. Where such a file goes is up to
    them, and Windows cannot say it."""
    return bool(getattr(os.stat(path), "st_file_attributes", 0) & _ONLY_ONLINE)


class NoBinForIt(OSError):
    """Windows would delete this file for good. It is still where it was."""


class GoneForGood(OSError):
    """The file did not end up in the bin, and is not where it was."""


def to_bin(path: str, may_be_for_good: bool = False) -> str | None:
    """Delete ``path``. ``may_be_for_good``: also where there is no bin for it.

    Returns where it lies in the bin, or None when that is not known or it is gone for good.
    """
    if sys.platform != "win32":
        from send2trash import send2trash

        send2trash(path)
        return None
    # Of the path as it was given: without the prefix, a long one may not be found.
    given, path = path, _as_the_shell_takes_it(path)
    if not may_be_for_good and is_only_online(given):
        raise NoBinForIt(None, "the file is only online", path)
    pythoncom.CoInitialize()
    try:
        watcher = _Watcher(may_be_for_good)
        try:
            work = pythoncom.CoCreateInstance(
                shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL, shell.IID_IFileOperation
            )
            work.SetOperationFlags(_HOW)
            item = shell.SHCreateItemFromParsingName(path, None, shell.IID_IShellItem)
            work.DeleteItem(item, pythoncom.WrapObject(watcher, shell.IID_IFileOperationProgressSink))
            with _no_to_every_question(path):
                work.PerformOperations()
            is_stopped = work.GetAnyOperationsAborted()
        except pywintypes.com_error as error:
            if watcher.is_refused:
                raise NoBinForIt(None, "no Recycle Bin for this file", path) from error
            raise OSError(None, error.strerror, path, error.hresult) from error
        if watcher.is_refused:
            raise NoBinForIt(None, "no Recycle Bin for this file", path)
        if is_stopped or watcher.has_failed or (watcher.place is None and os.path.exists(given)):
            raise OSError(None, "Windows did not delete it", path)
        if watcher.place is None and not may_be_for_good:
            raise GoneForGood(None, "deleted, but not in the Recycle Bin", path)
        return watcher.place
    finally:
        pythoncom.CoUninitialize()
