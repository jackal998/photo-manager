"""Made-up disks, drive letters, links and shares on a Windows computer that is thrown away afterwards.

Needs administrator rights. Only for a runner of GitHub or a virtual machine: it makes disks and
changes the settings of their Recycle Bins.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

if sys.platform == "win32":
    import winreg

_VOLUMES_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
_VIRTUAL_DISK_ACCESS_DETACH = 0x00040000


def _run(*command: str) -> str:
    done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=90)
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(command)}: {done.stdout} {done.stderr}")
    return done.stdout


def _power(command: str) -> str:
    return _run("powershell", "-NoProfile", "-Command", f"$ErrorActionPreference='Stop'; {command}")


@dataclass
class Disk:
    """A disk in a file, with a letter. Windows takes it for one that is built in."""

    file: Path
    letter: str

    def make(self, megabytes: int = 1200) -> None:
        self._part(
            f'create vdisk file="{self.file}" maximum={megabytes} type=expandable',
            f'select vdisk file="{self.file}"',
            "attach vdisk",
            "create partition primary",
            f"format fs=ntfs quick label=made_up_{self.letter}",
            f"assign letter={self.letter}",
        )

    @property
    def root(self) -> Path:
        return Path(f"{self.letter}:\\")

    def set_bin(self, megabytes: int, is_off: bool = False) -> None:
        """As the properties of the Recycle Bin on the desktop write it down."""
        volume = re.search(r"\{.+\}", _run("mountvol", f"{self.letter}:\\", "/L"))
        assert volume is not None
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_VOLUMES_KEY}\{volume[0]}") as key:
            winreg.SetValueEx(key, "MaxCapacity", 0, winreg.REG_DWORD, megabytes)
            winreg.SetValueEx(key, "NukeOnDelete", 0, winreg.REG_DWORD, int(is_off))

    def pull(self) -> None:
        """Take the disk away at once, whoever uses it: nobody is asked, as with a plug."""
        dll = ctypes.WinDLL("virtdisk")
        kind, handle = (ctypes.c_byte * 20)(), ctypes.c_void_p()
        error = dll.OpenVirtualDisk(
            kind, ctypes.c_wchar_p(str(self.file)), _VIRTUAL_DISK_ACCESS_DETACH, 0, None, ctypes.byref(handle)
        )
        error = error or dll.DetachVirtualDisk(handle, 0, 0)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
        if error:
            raise OSError(error, "the disk could not be taken away")

    def away(self) -> None:
        """For good, also when it is away already or was not finished."""
        if self.root.exists():
            self.pull()

    def plug_in(self) -> None:
        self._part(f'select vdisk file="{self.file}"', "attach vdisk")
        if not self.root.exists():
            self._part(f'select vdisk file="{self.file}"', "select partition 1", f"assign letter={self.letter}")

    def empty_bin(self) -> None:
        """As the user does it on the desktop, without the question."""
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, f"{self.letter}:\\", 0x1 | 0x2 | 0x4)

    def in_bin(self) -> dict[str, str]:
        """The name and the SHA-256 of each file that lies in the bin. The name is in the note
        that Windows puts beside it."""
        found = {}
        for note in (self.root / "$Recycle.Bin").glob("*/$I*"):
            file = note.with_name("$R" + note.name[2:])
            if file.is_file():
                name = note.read_bytes()[28:].decode("utf-16-le").rstrip("\0")
                found[name.rsplit("\\", 1)[-1]] = sha256(file)
        return found

    def _part(self, *lines: str) -> None:
        script = self.file.with_suffix(".txt")
        script.write_text("\n".join(lines) + "\n", encoding="ascii")
        _run("diskpart", "/s", str(script))


def sha256(path: str | os.PathLike[str]) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def letter_for(letter: str, folder: Path) -> None:
    _run("subst", f"{letter}:", str(folder))


def letter_away(letter: str) -> None:
    _run("subst", f"{letter}:", "/D")


def link(place: Path, target: Path) -> None:
    """A junction, as "mklink /J" makes it."""
    _run("cmd", "/c", "mklink", "/J", str(place), str(target))


def share(name: str, folder: Path, letter: str) -> None:
    r"""``folder`` as \\localhost\name, and with a letter."""
    _power(f"New-SmbShare -Name '{name}' -Path '{folder}' -FullAccess ([Security.Principal.WindowsIdentity]::GetCurrent().Name)")
    _run("net", "use", f"{letter}:", rf"\\localhost\{name}", "/persistent:no")


def net_letter_away(letter: str) -> None:
    _run("net", "use", f"{letter}:", "/delete", "/y")


def share_away(name: str) -> None:
    _power(f"Remove-SmbShare -Name '{name}' -Force")
