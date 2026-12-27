"""The places where a user keeps photos: their own folders and the drives, and the Recycle Bin."""

from __future__ import annotations

import os
from pathlib import Path
import string
import sys
from typing import Any

from infrastructure.deleted_places import ask_all, is_fixed

_SHELL_FOLDERS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
# Windows keeps the place of Downloads under its known-folder id only.
_FOLDERS = {
    "pictures": ("My Pictures", "Pictures"),
    "desktop": ("Desktop", "Desktop"),
    "downloads": ("{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"),
}


def own_folders() -> list[dict[str, str]]:
    """``name`` and ``path`` of Pictures, Desktop and Downloads, as far as they exist."""
    paths = [_moved_to(value) or str(Path.home() / usual) for value, usual in _FOLDERS.values()]
    is_there = ask_all(os.path.isdir, paths, lambda path: True)
    return [
        {"name": name, "path": path}
        for name, path, is_folder in zip(_FOLDERS, paths, is_there, strict=True)
        if is_folder
    ]


def _moved_to(value: str) -> str | None:
    """Where the user or OneDrive has put this folder."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _SHELL_FOLDERS) as key:
            return os.path.expandvars(str(winreg.QueryValueEx(key, value)[0]))
    except OSError:
        return None


def drives() -> list[dict[str, Any]]:
    """``path`` of each drive, the ``name`` the user gave it ("" when it has none), and
    whether it is on the ``network``."""
    if sys.platform != "win32":
        return [{"name": "", "path": "/", "network": False}]
    import ctypes

    in_use = ctypes.windll.kernel32.GetLogicalDrives()
    roots = [f"{letter}:\\" for at, letter in enumerate(string.ascii_uppercase) if in_use >> at & 1]
    # A drive that does not answer is shown by its letter. An empty card reader answers no.
    return [drive for drive in ask_all(_drive, roots, _unnamed) if drive is not None]


def _drive(root: str) -> dict[str, Any] | None:
    return {**_unnamed(root), "name": _volume_name(root)} if os.path.isdir(root) else None


def _unnamed(root: str) -> dict[str, Any]:
    return {"name": "", "path": root, "network": not is_fixed(root[:2])}


def _volume_name(root: str) -> str:
    import ctypes

    name = ctypes.create_unicode_buffer(261)
    found = ctypes.windll.kernel32.GetVolumeInformationW(root, name, len(name), None, None, None, None, 0)
    return name.value if found else ""


def open_recycle_bin() -> bool:
    """Open the Recycle Bin in a window of its own. False where there is none."""
    if sys.platform != "win32":
        return False
    os.startfile("shell:RecycleBinFolder")
    return True
