"""What becomes of a file that is sent to the Recycle Bin, by the drive it lies on.

"It goes to the Recycle Bin" is only true for a disk of this computer. Windows has no
bin for a network drive or a USB stick and deletes at once; a NAS may keep a bin of its
own. And a bin has a size: when more goes in, Windows may remove for good what lies in it
longest, now or later; one file larger than the bin it deletes for good at once.
"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from dataclasses import dataclass
import os
import shutil
import sys
from threading import Thread
import time
from typing import TypeVar

BIN = "bin"
NAS_BIN = "nas_bin"
GONE = "gone"
AWAY = "away"  # nobody could look: it does not answer

# The recycle folder of a share on a Synology NAS.
_NAS_BIN_FOLDER = "#recycle"

# GetDriveTypeW: a disk built in or plugged in as a disk. Only these have a bin.
_DRIVE_FIXED = 3
_DRIVE_NETWORK = 4
_POLICIES_KEY = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
_VOLUMES_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"

# A network drive that is switched off keeps a question waiting for half a minute.
_PATIENCE_S = 3.0
# The disks of this computer answer in a few thousandths of a second.
_AT_ONCE_S = 0.2
# How much is in a bin takes Windows longer to say, the more files are in it.
_BIN_PATIENCE_S = 20.0

T = TypeVar("T")
A = TypeVar("A")


def ask_all(
    question: Callable[[A], T], drives: list[A], no_answer: Callable[[A], T], patience: float | None = None
) -> list[T]:
    """``question`` for each drive, all at the same time, for a few seconds at most."""
    answers: dict[int, T] = {}
    threads = [
        Thread(target=lambda at=at, drive=drive: answers.update({at: question(drive)}), daemon=True)
        for at, drive in enumerate(drives)
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + (_PATIENCE_S if patience is None else patience)
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    known = dict(answers)
    return [known[at] if at in known else no_answer(drive) for at, drive in enumerate(drives)]


@dataclass(frozen=True)
class DriveBin:
    """The bin of one drive. ``size``: how many bytes it holds, None when not known."""

    kind: str
    size: int | None = None

    @property
    def holds(self) -> int | None:
        """What the app lets it hold: Windows also counts what it writes about each file."""
        return None if self.size is None else self.size - self.size // 100


def drive_of(path: str) -> str:
    """ "D:" or "\\\\SERVER\\SHARE": in upper case, as "d:" and "D:" are one drive."""
    # Asked for each file of a list: taking a path apart takes ten times as long.
    return path[:2].upper() if path[1:2] == ":" else os.path.splitdrive(path)[0].upper()


def drive_bin(drive: str) -> DriveBin:
    """The bin of ``drive``, as :func:`drive_of` names it, on this computer."""
    if sys.platform != "win32":
        return DriveBin(BIN)
    kind = drive_type(drive)
    if kind == _DRIVE_FIXED:
        return _windows_bin(drive)
    # On a stick such a folder is only a copy: nobody puts files there.
    has_nas_bin = kind == _DRIVE_NETWORK and os.path.isdir(f"{drive}\\{_NAS_BIN_FOLDER}")
    return DriveBin(NAS_BIN if has_nas_bin else GONE)


# What each drive said last. Only to count with while one is slow.
_last_said: dict[str, DriveBin] = {}


def last_said(drive: str) -> DriveBin | None:
    return _last_said.get(drive)


def drive_bins(drives: list[str]) -> dict[str, DriveBin]:
    """The bin of each drive. AWAY for one that does not answer: nothing there may go, also
    when the user would agree to it, because nobody can tell him what becomes of it."""
    return dict(zip(drives, ask_all(_ask, drives, lambda drive: DriveBin(AWAY)), strict=True))


def disk_bins(drives: list[str]) -> dict[str, DriveBin]:
    """The same for the disks of this computer only, at once: a NAS that sleeps takes seconds.
    Without the others: only a disk has a bin with a size, so no number waits for them."""
    found = ask_all(
        lambda drive: [_ask(drive)] if _is_disk(drive) else [], drives, lambda drive: [DriveBin(AWAY)], _AT_ONCE_S
    )
    return {drive: one for drive, some in zip(drives, found, strict=True) for one in some}


def late_disks(bins: dict[str, DriveBin]) -> list[str]:
    """The disks of this computer among those that are AWAY."""
    away = [drive for drive, found in bins.items() if found.kind == AWAY]
    are_disks = ask_all(_is_disk, away, lambda drive: True, _AT_ONCE_S)
    return [drive for drive, is_one in zip(away, are_disks, strict=True) if is_one]


def _ask(drive: str) -> DriveBin:
    """In a thread of its own, so an answer that comes too late is still there the next time."""
    _last_said[drive] = found = drive_bin(drive)
    return found


def _is_disk(drive: str) -> bool:
    return sys.platform != "win32" or (not drive.startswith("\\\\") and is_fixed(drive))


def bin_rooms(drives: list[str]) -> dict[str, int | None]:
    """How many bytes still fit in the bin of each of these disks, or None when nobody can say
    now. Without a disk that has no bin (any more) or one of unknown size."""
    bins = drive_bins(drives)
    sizes = {drive: found.holds for drive, found in bins.items() if found.kind == BIN and found.holds}
    used = bins_used(list(sizes), _BIN_PATIENCE_S)
    rooms = {drive: None if (taken := used[drive]) is None else max(0, size - taken) for drive, size in sizes.items()}
    return rooms | {drive: None for drive, found in bins.items() if found.kind == AWAY}


def bins_used(drives: list[str], patience: float | None = None) -> dict[str, int | None]:
    return dict(zip(drives, ask_all(bin_used, drives, lambda drive: None, patience), strict=True))


class _BinInfo(ctypes.Structure):  # SHQUERYRBINFO
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def bin_used(drive: str) -> int | None:
    """How many bytes are in the bin of this disk now, or None when that cannot be known."""
    if sys.platform != "win32":
        return 0
    query = ctypes.windll.shell32.SHQueryRecycleBinW
    query.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(_BinInfo)]
    query.restype = ctypes.c_long
    info = _BinInfo(cbSize=ctypes.sizeof(_BinInfo))
    if query(drive + "\\", ctypes.byref(info)) == 0:
        return info.i64Size
    return used_by_its_notes(drive + "\\")


def used_by_its_notes(disk: str) -> int | None:
    """The same from the folder of the bin, for a disk of which Windows does not say it, as it
    may be when something is wrong with the bin. Beside each deleted file, "$R...", lies
    a note, "$I...", with its size in the second eight bytes. Some notes stay when the file
    is long gone."""
    try:
        users = [entry.path for entry in os.scandir(os.path.join(disk, "$Recycle.Bin")) if entry.is_dir()]
    except FileNotFoundError:
        return 0 if os.path.isdir(disk) else None
    except OSError:
        return None
    total = 0
    for folder in users:
        try:
            names = {entry.name.upper() for entry in os.scandir(folder)}
        except OSError:  # of another user
            continue
        for name in names:
            if not name.startswith("$I") or f"$R{name[2:]}" not in names:
                continue
            try:
                with open(os.path.join(folder, name), "rb") as file:
                    total += int.from_bytes(file.read(16)[8:], "little")
            except OSError:  # gone since
                continue
    return total


def is_fixed(drive: str) -> bool:
    """A disk of this computer, and not one of the network, a stick or a card."""
    return drive_type(drive) == _DRIVE_FIXED


def drive_type(drive: str) -> int:
    kernel32 = ctypes.windll.kernel32
    kernel32.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    kernel32.GetDriveTypeW.restype = ctypes.c_uint
    return kernel32.GetDriveTypeW(drive + "\\")


def _windows_bin(drive: str) -> DriveBin:
    settings = _bin_settings(drive)
    if settings is None or settings.get("NukeOnDelete") or _are_bins_off():
        return DriveBin(GONE)
    megabytes = settings.get("MaxCapacity")
    return DriveBin(BIN, megabytes * 1024 * 1024 if megabytes else _usual_size(drive))


def _usual_size(drive: str) -> int | None:
    """About what Windows gives the bin of a disk while the user sets nothing: a twentieth."""
    try:
        return shutil.disk_usage(drive + "\\").total // 20
    except OSError:
        return None


def _are_bins_off() -> bool:
    """Whether the owner of the computer turned all bins off, by a policy."""
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, _POLICIES_KEY) as key:
                if winreg.QueryValueEx(key, "NoRecycleFiles")[0]:
                    return True
        except OSError:
            continue
    return False


def _bin_settings(drive: str) -> dict[str, int] | None:
    """What Windows keeps about the bin of a disk: whether files skip it, and its size in MB.
    Empty for a disk that never had anything deleted: its bin is there. None when Windows
    does not know the disk."""
    import winreg

    name = ctypes.create_unicode_buffer(64)
    if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(drive + "\\", name, len(name)):
        return None
    volume = name.value[name.value.find("{") : name.value.find("}") + 1]
    found = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{_VOLUMES_KEY}\{volume}") as key:
            for at in range(winreg.QueryInfoKey(key)[1]):
                setting, value, _ = winreg.EnumValue(key, at)
                if isinstance(value, int):
                    found[setting] = value
    except FileNotFoundError:
        return {}
    return found
