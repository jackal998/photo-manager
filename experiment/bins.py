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


if len(sys.argv) > 1:  # one case in a process of its own: Windows keeps the settings it has read
    how, path = sys.argv[1:]
    out = send2trash(path) if how == "send2trash" else delete(path, how == "strict")
    print(f"  {how:10} still there: {os.path.exists(path)}  {out}")
    sys.exit()


def fresh(path, size, hows=("strict", "loose", "send2trash")):
    for how in hows:
        make(path, size)
        done = subprocess.run([sys.executable, "-X", "utf8", __file__, how, path], capture_output=True, text=True)
        print(done.stdout.rstrip(), done.stderr[-300:])
        print("             bin:", sorted(size for _, size in in_bin("V:\\")), used("V:\\"))


vhd("lettered", "letter=V")
print("\n=== nothing set")
fresh(r"V:\t\a.bin", 1000)
settings("V:\\", MaxCapacity=2, NukeOnDelete=0)
print("\n=== 5 MB, bin of 2 MB")
fresh(r"V:\t\large.bin", 5_000_000)
print("\n=== 1.99 MB, bin of 2 MB")
fresh(r"V:\t\just.bin", 2_090_000, ("strict",))
print("\n=== five files of 0.9 MB, each in a new process")
for at in range(5):
    fresh(rf"V:\t\part{at}.bin", 900_000 + at, ("strict",))
settings("V:\\", NukeOnDelete=1)
print("\n=== turned off")
fresh(r"V:\t\off.bin", 1000)
settings("V:\\", NukeOnDelete=0, MaxCapacity=200)
print("\n=== turned off while this process runs, which has deleted there before")
make(r"V:\t\one.bin"); print(delete(r"V:\t\one.bin"))
settings("V:\\", NukeOnDelete=1)
make(r"V:\t\two.bin"); print(delete(r"V:\t\two.bin"), os.path.exists(r"V:\t\two.bin"))
shell.SHChangeNotify(shellcon.SHCNE_ASSOCCHANGED, shellcon.SHCNF_IDLIST | shellcon.SHCNF_FLUSH, None, None)
make(r"V:\t\three.bin"); print("after a notice", delete(r"V:\t\three.bin"), os.path.exists(r"V:\t\three.bin"))
# Whether the user sees this in a policy:
key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer", 0, winreg.KEY_ALL_ACCESS)
winreg.SetValueEx(key, "NoRecycleFiles", 0, winreg.REG_DWORD, 1)
settings("V:\\", NukeOnDelete=0)
print("\n=== turned off by a policy")
fresh(r"V:\t\policy.bin", 1000)
