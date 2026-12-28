"""What Windows does with a file sent to the Recycle Bin, case by case, on a throwaway machine."""
import ctypes
import os
import platform
import subprocess
import sys
import traceback
import winreg

import pythoncom
import pywintypes
import winerror
from send2trash import send2trash
from send2trash.win.IFileOperationProgressSink import FileOperationProgressSink
from win32com.server.exception import COMException
from win32com.shell import shell, shellcon

VOLUMES = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"


class Sink(FileOperationProgressSink):
    def __init__(self, strict):
        super().__init__()
        self.strict, self.seen, self.post = strict, [], []

    def PreDeleteItem(self, flags, item):
        self.seen.append(hex(flags))
        if self.strict and not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE:
            raise COMException("no bin", scode=winerror.E_ABORT)
        return 0

    def PostDeleteItem(self, flags, item, hr, new):
        self.post.append((hex(flags), hex(hr & 0xFFFFFFFF), new.GetDisplayName(shellcon.SHGDN_FORPARSING) if new else None))


def delete(path, strict=True, extra=0):
    pythoncom.CoInitialize()
    sink = Sink(strict)
    try:
        op = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL, shell.IID_IFileOperation)
        op.SetOperationFlags(
            shellcon.FOF_NOCONFIRMATION | shellcon.FOF_NOERRORUI | shellcon.FOF_SILENT
            | shellcon.FOFX_EARLYFAILURE | 0x20000000 | 0x00080000 | extra
        )
        item = shell.SHCreateItemFromParsingName(path, None, shell.IID_IShellItem)
        op.DeleteItem(item, pythoncom.WrapObject(sink, shell.IID_IFileOperationProgressSink))
        out = ("result", op.PerformOperations(), "aborted", op.GetAnyOperationsAborted())
    except pywintypes.com_error as error:
        out = ("com_error", hex(error.hresult & 0xFFFFFFFF), error.strerror)
    finally:
        pythoncom.CoUninitialize()
    return out, "flags", sink.seen, "post", sink.post


def make(path, size=1000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as file:
        file.write(os.urandom(size))
    return path


def in_bin(root):
    total = []
    for folder, _, names in os.walk(os.path.join(root, "$Recycle.Bin")):
        total += [(name, os.path.getsize(os.path.join(folder, name))) for name in names if name.upper().startswith("$R")]
    return total


def case(name, path, size=1000, root=None):
    print(f"\n=== {name}: {path[:80]} ({size} bytes)")
    for how in ("strict", "loose", "send2trash"):
        try:
            make(path, size)
            before = len(in_bin(root)) if root else None
            if how == "send2trash":
                try:
                    out = ("no error", send2trash(path))
                except OSError as error:
                    out = (type(error).__name__, str(error), getattr(error, "winerror", None))
            else:
                out = delete(path, how == "strict")
            print(f"  {how:10} still there: {os.path.exists(path)}  {out}")
            if root:
                print(f"             in the bin: {before} -> {len(in_bin(root))}")
        except Exception:
            traceback.print_exc(file=sys.stdout)


def run(*args, text=None):
    done = subprocess.run(args, input=text, capture_output=True, text=True, errors="replace")
    print("$", " ".join(args), "->", done.returncode, (done.stdout + done.stderr).strip()[-300:])


def vhd(name, assign):
    script = fr"C:\{name}.txt"
    with open(script, "w") as file:
        file.write(
            f"create vdisk file=C:\\{name}.vhdx maximum=300 type=expandable\nselect vdisk file=C:\\{name}.vhdx\n"
            f"attach vdisk\ncreate partition primary\nformat fs=ntfs quick label={name}\nassign {assign}\n"
        )
    run("diskpart", "/s", script)


def volume_id(root):
    buffer = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(root, buffer, 64)
    return buffer.value[buffer.value.find("{"):buffer.value.find("}") + 1] if ok else None


def volume_path(path):
    buffer = ctypes.create_unicode_buffer(300)
    ok = ctypes.windll.kernel32.GetVolumePathNameW(path, buffer, 300)
    return buffer.value if ok else None


def settings(root, **values):
    key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, rf"{VOLUMES}\{volume_id(root)}", 0, winreg.KEY_ALL_ACCESS)
    for name, value in values.items():
        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)
    print("settings", root, values)


def used(root):
    class Info(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("size", ctypes.c_int64), ("items", ctypes.c_int64)]

    info = Info(ctypes.sizeof(Info))
    query = ctypes.windll.shell32.SHQueryRecycleBinW
    query.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    return query(root, ctypes.byref(info)), info.size, info.items


print(platform.platform(), sys.version)
run("cmd", "/c", "ver")
case("plain file", r"C:\exp\plain.bin", root="C:\\")
case("network place without a bin", r"\\localhost\C$\exp\net.bin", root="C:\\")

os.makedirs(r"C:\mnt\vol", exist_ok=True)
vhd("mounted", r"mount=C:\mnt\vol")
vhd("lettered", "letter=V")
print("volume path of the mounted folder:", volume_path(r"C:\mnt\vol\a\b.bin"), volume_id("C:\\mnt\\vol\\"))
case("volume mounted as a folder", r"C:\mnt\vol\a\m.bin", root="C:\\mnt\\vol")
print("in the bin of C:", len(in_bin("C:\\")), "SHQuery mounted", used("C:\\mnt\\vol\\"))

os.makedirs(r"V:\real", exist_ok=True)
run("cmd", "/c", "mklink", "/J", r"C:\exp\junction", r"V:\real")
run("cmd", "/c", "mklink", "/D", r"C:\exp\netlink", r"\\localhost\C$\exp\far")
make(r"C:\exp\far\x.bin")
print("volume path through a junction:", volume_path(r"C:\exp\junction\a.bin"), os.path.realpath(r"C:\exp\junction\a.bin"))
print("volume path through a link:", volume_path(r"C:\exp\netlink\a.bin"), os.path.realpath(r"C:\exp\netlink\a.bin"))
case("through a junction to another disk", r"C:\exp\junction\j.bin", root="V:\\")
case("through a link to a network place", r"C:\exp\netlink\n.bin", root="C:\\")

run("subst", "X:", r"C:\exp")
print("X: volume", volume_id("X:\\"), volume_path("X:\\plain.bin"), "type", ctypes.windll.kernel32.GetDriveTypeW("X:\\"))
case("subst drive", r"X:\s.bin", root="C:\\")

case("disk with a letter, nothing set", r"V:\t\v.bin", root="V:\\")
settings("V:\\", MaxCapacity=2, NukeOnDelete=0)
case("larger than the bin (2 MB set)", r"V:\t\large.bin", 5_000_000, root="V:\\")
print("used", used("V:\\"))
print("\n=== five files of 0.9 MB into a bin of 2 MB")
for at in range(5):
    path = make(rf"V:\t\part{at}.bin", 900_000 + at)
    print(" ", at, delete(path), "still there", os.path.exists(path), "bin", sorted(size for _, size in in_bin("V:\\")), used("V:\\"))
settings("V:\\", NukeOnDelete=1)
case("bin turned off", r"V:\t\off.bin", root="V:\\")

deep = "\\".join(["C:\\exp"] + ["d" * 60] * 5) + "\\deep.bin"
os.makedirs("\\\\?\\" + os.path.dirname(deep), exist_ok=True)
print("\nlong path", len(deep))
for strict in (True, False):
    with open("\\\\?\\" + deep, "wb") as file:
        file.write(b"x" * 1000)
    for name in (deep, "\\\\?\\" + deep):
        print("  strict" if strict else "  loose ", name[:8], delete(name, strict), "still there", os.path.exists("\\\\?\\" + deep))
try:
    print("  send2trash", send2trash(deep), "still there", os.path.exists("\\\\?\\" + deep))
except OSError as error:
    print("  send2trash", error, "still there", os.path.exists("\\\\?\\" + deep))
