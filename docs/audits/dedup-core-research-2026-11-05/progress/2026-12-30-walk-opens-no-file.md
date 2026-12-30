# 2026-12-30: finding the files opens none that is known

In a scan of the owner's 40,272 files where nothing changed, finding them took 175 s, 86 s of
it on the local disk. #1169 had taken away one question to the disk per file. One was left:
HEIC, PNG, GIF, WebP and RAW files were opened for their first 12 bytes, as their endings are
often wrong. `read_files.sqlite` has that type for each file that has not changed.

- With a memory, the walk goes by the ending and says that it is not sure. An unchanged file
  gets its type from the memory; only the others are opened, after that.
- When a file cannot be opened at that moment, the scan goes on with the ending, as before,
  and keeps nothing of that file. The next scan looks again.
- The memory keeps its recipe, so nothing is read again after the update.

After #1171 such a scan takes 192 s, and finding the files is 128 s of it.

Measured there, four scans in a row: finding the files 28 to 32 s with master and 3 to 4 s with
this, the whole scan 112 to 124 s and 84 to 85 s, no row differs. The opening is the slow part
on the NAS (10 to 77 s for the same 5,324 files), the listing takes 2 s. After hours of rest it
is not measured yet.

A review found that master had been healing itself: a file that a program was still copying when
its type was looked up, and that was complete when it was read, kept the wrong type, and the next
walk noticed. Without that look the type was wrong for good, and with it which file is kept. The
type is checked against the bytes that are read now, and if they differ nothing is kept.
