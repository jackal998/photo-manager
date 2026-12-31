import subprocess, sys
from pathlib import Path
E = {
 "asks_nothing": [("infrastructure/deleted_places.py", 'if settings is None or settings.get("NukeOnDelete") or _are_bins_off():', "settings = settings or {}\n    if False:"),
                  ("infrastructure/to_bin.py", "and not self._may_be_for_good:", "and False:"),
                  ("infrastructure/to_bin.py", "if watcher.place is None and not may_be_for_good:", "if False:")],
 "only_windows_refuses": [("infrastructure/deleted_places.py", 'if settings is None or settings.get("NukeOnDelete") or _are_bins_off():', "settings = settings or {}\n    if False:")],
 "room_for_all": [("infrastructure/deleted_places.py", "megabytes * 1024 * 1024 if megabytes", "megabytes * 1024**3 if megabytes")],
}
for path, a, b in E[sys.argv[1]]:
    t = Path(path).read_text(encoding="utf-8"); assert t.count(a) == 1, a
    Path(path).write_text(t.replace(a, b), encoding="utf-8")
cases = {"room_for_all": ["small"]}.get(sys.argv[1], ["off", "subst"])
subprocess.run([sys.executable, "-m", "qa.windows.rare_deletes", "--out", sys.argv[2], *[x for c in cases for x in ("--case", c)]])
subprocess.run(["git", "checkout", "infrastructure"], check=True)
