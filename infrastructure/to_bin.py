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

import os
import sys

if sys.platform == "win32":
    # At the top, so that a package without them fails at once and not at the first delete.
    import pythoncom
    import pywintypes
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
            self.place: str | None = None

        def PreDeleteItem(self, flags: int, item: object) -> None:
            if not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE and not self._may_be_for_good:
                self.is_refused = True
                raise COMException("no bin", scode=winerror.E_ABORT)

        def PostDeleteItem(self, flags: int, item: object, result: int, in_bin: object) -> None:
            if in_bin:
                self.place = in_bin.GetDisplayName(shellcon.SHGDN_FORPARSING)


def _as_the_shell_takes_it(path: str) -> str:
    """A full path without the prefix for long ones, which the Explorer does not know."""
    if path.startswith("\\\\?\\UNC\\"):
        path = "\\\\" + path[8:]
    elif path.startswith("\\\\?\\"):
        path = path[4:]
    return os.path.abspath(path)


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
    pythoncom.CoInitialize()
    try:
        watcher = _Watcher(may_be_for_good)
        try:
            work = pythoncom.CoCreateInstance(
                shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL, shell.IID_IFileOperation
            )
            work.SetOperationFlags(_HOW)
            item = shell.SHCreateItemFromParsingName(_as_the_shell_takes_it(path), None, shell.IID_IShellItem)
            work.DeleteItem(item, pythoncom.WrapObject(watcher, shell.IID_IFileOperationProgressSink))
            work.PerformOperations()
            is_stopped = work.GetAnyOperationsAborted()
        except pywintypes.com_error as error:
            if watcher.is_refused:
                raise NoBinForIt(None, "no Recycle Bin for this file", path) from error
            raise OSError(None, error.strerror, path, error.hresult) from error
        if is_stopped:
            raise OSError(None, "Windows stopped the delete", path)
        if watcher.place is None and not may_be_for_good:
            raise GoneForGood(None, "deleted, but not in the Recycle Bin", path)
        return watcher.place
    finally:
        pythoncom.CoUninitialize()
