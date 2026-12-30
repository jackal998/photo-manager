"""What tells, without reading it, that a file is the one that was read before.

Size and modification date are not enough: a program that writes a rating into a photo may
fill free space in it and put the old date back. The file system notes a second time for
itself, whenever anything in or about the file changes, and programs do not set that one
back. On Windows it is the ``ChangeTime``, which Python does not show; elsewhere it is
``st_ctime``. Where there is none (FAT, exFAT, some servers) the file has no stamp and is
read again every time.

Some servers do give one, and it is only a copy of the modification date (seen on a NAS,
2026-12-29). A program that writes a new file and renames it is noticed there by the number
of the file. One that writes into the file and puts the old date back is not. So a file whose
two times are the same is read again before it is deleted: ``tells_every_change``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import NamedTuple


# A server can round one of the two.
_SAME_TIME_NS = 2 * 10**9


class FileStamp(NamedTuple):
    size: int
    mtime_ns: int
    number: int  # of the file, on its volume
    created_ns: int
    changed_ns: int

    @property
    def tells_every_change(self) -> bool:
        """False when the time of the last change may be a copy of the modification date."""
        return abs(self.changed_ns - self.mtime_ns) > _SAME_TIME_NS


def stamp_of(path: Path) -> FileStamp | None:
    """None when the file system does not say when the file last changed.

    Raises ``OSError`` when nobody can look."""
    if sys.platform != "win32":
        return _stamp(os.stat(path), None)
    fd = _open_to_look(path)
    try:
        return stamp_of_open(fd)
    finally:
        os.close(fd)


def stamp_of_open(fd: int) -> FileStamp | None:
    """The same for a file that is open."""
    return _stamp(os.fstat(fd), fd)


def _stamp(seen: os.stat_result, fd: int | None) -> FileStamp | None:
    changed = seen.st_ctime_ns if sys.platform != "win32" or fd is None else _change_time(fd)
    if not changed:
        return None
    created = getattr(seen, "st_birthtime_ns", seen.st_ctime_ns)
    return FileStamp(seen.st_size, seen.st_mtime_ns, seen.st_ino, created, changed)


if sys.platform == "win32":  # pragma: no cover - the coverage gate runs on every system
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _FILE_READ_ATTRIBUTES = 0x80
    _SHARE_ALL = 0x7
    _OPEN_EXISTING = 3
    _FILE_BASIC_INFO = 0

    class _BasicInfo(ctypes.Structure):
        _fields_ = [
            ("created", ctypes.c_longlong),
            ("accessed", ctypes.c_longlong),
            ("written", ctypes.c_longlong),
            ("changed", ctypes.c_longlong),
            ("attributes", wintypes.DWORD),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    _kernel32.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ]
    _INVALID = wintypes.HANDLE(-1).value
    _WINDOWS_ZERO = 116_444_736_000_000_000  # 1970, in steps of 100 ns since 1601

    def _open_to_look(path: Path) -> int:
        """Only to look: it does not fetch a file that is only online, and nobody is kept
        from writing or deleting it."""
        handle = _kernel32.CreateFileW(
            str(path), _FILE_READ_ATTRIBUTES, _SHARE_ALL, None, _OPEN_EXISTING, 0, None
        )
        if handle in (None, _INVALID):
            raise ctypes.WinError(ctypes.get_last_error())
        return msvcrt.open_osfhandle(handle, os.O_RDONLY)

    def _change_time(fd: int) -> int:
        info = _BasicInfo()
        done = _kernel32.GetFileInformationByHandleEx(
            msvcrt.get_osfhandle(fd), _FILE_BASIC_INFO, ctypes.byref(info), ctypes.sizeof(info)
        )
        return (info.changed - _WINDOWS_ZERO) * 100 if done and info.changed > 0 else 0
