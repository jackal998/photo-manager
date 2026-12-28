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
disk("lettered", "ntfs", "letter=V")
run("select volume V\nassign mount=C:\\mnt\\both\n", "both") if os.makedirs(r"C:\mnt\both") is None else None
for folder in (r"C:\mnt\vol\x", r"V:\real", r"C:\mnt\both\y", r"C:\exp\far", r"C:\exp\near"):
    os.makedirs(folder, exist_ok=True)
for how, link, target in (
    ("/J", r"C:\exp\junction", r"V:\real"), ("/D", r"C:\exp\symbolic", r"V:\real"), ("/J", r"C:\exp\to_near", r"C:\exp\near"),
    ("/D", r"C:\exp\netlink", r"\\localhost\C$\exp\far"), ("/D", r"C:\exp\deadlink", r"\\no-such-host\share\x"),
    ("/D", r"C:\exp\nowhere", r"C:\exp\is not there"), ("/D", r"C:\exp\to_junction", r"C:\exp\junction"),
    ("/D", r"C:\exp\to_mounted", r"C:\mnt\vol\x"),
):
    subprocess.run(["cmd", "/c", "mklink", how, link, target], capture_output=True)
subprocess.run(["subst", "X:", r"C:\exp"])
subprocess.run(["net", "use", "N:", r"\\localhost\C$"], capture_output=True)
real = places.RealDrives([])
for path in (
    r"C:\exp\a.bin", r"C:\mnt\vol\x\a.bin", r"C:\mnt\both\y\a.bin", r"V:\real\a.bin", r"C:\exp\junction\a.bin",
    r"C:\exp\symbolic\a.bin", r"C:\exp\to_near\a.bin", r"C:\exp\netlink\a.bin", r"C:\exp\nowhere\a.bin",
    r"C:\exp\to_junction\deep\a.bin", r"C:\exp\to_mounted\a.bin", r"X:\a.bin", r"X:\junction\a.bin", r"N:\exp\a.bin",
    r"\\localhost\C$\exp\a.bin", r"C:\exp\deadlink\a.bin",
):
    started = time.perf_counter()
    drive = real.of(path)
    took = round((time.perf_counter() - started) * 1000)
    folder = os.path.dirname(path)
    does = ""
    try:
        if os.path.isdir(folder):
            make(path, 1000)
            does = "went to " + str(to_bin(path))
    except OSError as error:
        does = f"{type(error).__name__}"
    print(f"{path:34} {drive:20} {real.bins[drive].kind:8} {took:5} ms   Windows: {does}")
