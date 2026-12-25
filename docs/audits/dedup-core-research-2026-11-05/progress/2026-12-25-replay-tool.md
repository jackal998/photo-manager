# Replay tool

- `scripts/scan_replay.py` groups and marks a scanned library again without reading a
  photo. `export` runs a real scan and keeps the facts, `replay` runs the second half of
  the scan on them, `compare` says in numbers what differs. The facts stay on the owner's
  computer; the script writes nothing into the repository and prints no path.
- The second half of a scan is now `decide_and_write` in `scan_runner.py`, used by the scan
  and the replay. No step changed.
- Checked on 324 generated files (JPEG, PNG, HEIC, video; copies, smaller copies, moved
  shots, dark pictures) in four settings: master's scan, this branch's scan and the replay
  give the same rows. **Not checked on real photos yet.**
- What a replay cannot see: a change in reading, hashing or EXIF, the similarity number,
  and the hint on a small copy.
- Also measured, nothing changed: `_moved_edges` keeps 1,024 prepared pictures. With more
  dark, alike, ungrouped pictures than that, each comparison prepares one again: 1,100
  generated pictures take 153.5 s, 90.2 s without the limit. Comparing them in another order
  would change the reason text of some rows. Left as it is until a real library needs it.
