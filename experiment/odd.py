"""The app's own functions on odd disks, on a throwaway machine."""
import os
import stat
import subprocess
import time

from infrastructure import deleted_places as places
from infrastructure.to_bin import to_bin


def run(script, name):
    path = rf"C:\{name}.txt"
    with open(path, "w") as file:
        file.write(script)
    done = subprocess.run(["diskpart", "/s", path], capture_output=True, text=True, errors="replace")
    print(name, done.returncode, done.stdout.strip()[-60:])


def disk(name, fs, assign, size=300):
    run(f"create vdisk file=C:\\{name}.vhdx maximum={size} type=expandable\nselect vdisk file=C:\\{name}.vhdx\n"
        f"attach vdisk\ncreate partition primary\nformat fs={fs} quick\nassign {assign}\n", name)


def make(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as file:
        file.write(b"x" * size)
    return path


def attempt(name, path, size=1000):
    make(path, size)
    try:
        print(f"{name:34}", "->", to_bin(path))
    except OSError as error:
        print(f"{name:34}", type(error).__name__, error, "winerror", getattr(error, "winerror", None))
    print(f"{'':34} still there: {os.path.exists(path)}")


os.makedirs(r"C:\mnt\vol", exist_ok=True)
disk("mounted", "ntfs", r"mount=C:\mnt\vol")
attempt("C:", r"C:\exp\a.bin", 1111)
attempt("C: second", r"C:\exp\b.bin", 1111)
attempt("mounted", r"C:\mnt\vol\x\a.bin", 7000)
print("used C:", places.bin_used("C:"), " used mounted:", places.bin_used(r"C:\mnt\vol"))
print("its notes C:", places.used_by_its_notes("C:\\"), " mounted:", places.used_by_its_notes("C:\\mnt\\vol\\"))
print("bin of the mounted one:", places.drive_bin(r"C:\mnt\vol"), " of C:", places.drive_bin("C:"))
for fs, letter, size in (("fat32", "R", 300), ("exfat", "S", 300), ("refs", "T", 3000)):
    disk(fs, fs, f"letter={letter}", size)
    if os.path.exists(f"{letter}:\\"):
        attempt(fs, rf"{letter}:\p\a.bin")
        print(places.drive_bin(f"{letter}:"), places.bin_used(f"{letter}:"))
path = make(r"C:\exp\readonly.bin", 100)
os.chmod(path, stat.S_IREAD)
print("read-only:", to_bin(path), os.path.exists(path))
attempt("odd name", "C:\\exp\\照片 (1) & é 100%.jpg")
attempt("hidden folder", r"C:\exp\.hidden\a.jpg")
make(r"C:\exp\denied\a.bin", 10)
subprocess.run(["icacls", r"C:\exp\denied\a.bin", "/deny", "Everyone:(D)"], capture_output=True)
subprocess.run(["icacls", r"C:\exp\denied", "/deny", "Everyone:(DC)"], capture_output=True)
try:
    print("denied:", to_bin(r"C:\exp\denied\a.bin"))
except OSError as error:
    print("denied:", type(error).__name__, error, getattr(error, "winerror", None), os.path.exists(r"C:\exp\denied\a.bin"))
try:
    print("missing:", to_bin(r"C:\exp\nothing.bin"))
except OSError as error:
    print("missing:", type(error).__name__, error, getattr(error, "winerror", None))
files = [make(rf"C:\exp\many\{n}.bin", 2000) for n in range(400)]
from send2trash import send2trash  # noqa: E402
for name, call, part in (("own", to_bin, files[:200]), ("send2trash", send2trash, files[200:])):
    started = time.perf_counter()
    for one in part:
        call(one)
    print(name, "200 files", round(time.perf_counter() - started, 2), "s")
real = places.RealDrives([r"C:\mnt\vol\x\a.bin", r"C:\exp\a.bin"])
print("real drives:", {name: value for name, value in vars(real).items()})
