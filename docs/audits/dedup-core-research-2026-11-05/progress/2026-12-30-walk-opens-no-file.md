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

Not measured on the real library yet. That the 86 s are this opening is a guess: a virus
scanner looks at a file when it is opened for reading. The local session measures the parts.
