# The batch of 2026-12-29: what is on master, what was measured, what is left

For #1153, #1155 to #1165. What changed in grouping has a note of its own:
[frame is not the scene](2026-12-29-frame-is-not-the-scene.md) (#1164). Rules:
`docs/behaviour/rules.md` (`R-CLEAN-1` to `R-CLEAN-3`, `R-EXEC-5`, `R-DELETE-2`, `R-SCAN-25`).

## Measured on the main library, 40,241 files

| What | Before | After |
|---|---|---|
| Groups (#1164) | 7,606 | 7,618; 34 split, none new or grown |
| Delete marks, files of Keep best (#1164) | 12,588 and 10,218 | the same files |
| CLASSIFY, in turn on a busy computer (#1165) | 116.7 and 118.8 s | 77.1 and 75.3 s, every row the same |
| CLASSIFY on a free computer, whole batch | not measured | 36 to 39 s |
| Files found in the three real sources (#1155) | 13,556, 19,933, 6,882 | the same files in the same order |
| First answer of the simple page (#1162) | 1.22 s | 0.26 to 0.28 s, the same 11,472 pairs |

The numbers stand on the simple page after about 1 s. The goals set beforehand (0.8 s, 0.5 s from
the second time on) were **not** reached. Most of the rest is the start of the page. Cutting its
script in parts would save about 0.1 s and make the first opening of the full window slower, so
it was not done.

## What Execute and the simple cleanup now say about a file is true (#1158, #1160, #1161)

Before anything goes, the app looks for each drive whether files go to a Recycle Bin, how much
fits, and where a folder that is a link really lies. What would be gone for good needs a tick of
its own, what does not fit stays, and a drive that does not answer loses nothing. Right before
each file Windows has to confirm that it goes to the bin.

- **With real bins:** 200 copies on a NAS with a recycle folder and up to 100 on local disks, with
  Execute and with the simple cleanup, one file held open in each run. Every other file was in
  the bin, none was missing. 200 small files take 1 to 3 % longer.
- **Not with real devices of the owner:** USB stick, small bin, file larger than the bin, bin
  turned off, NAS that is off or loses its recycle folder in the middle, link to a NAS, drive
  letter of `subst`, OneDrive files that are only online.
- A list held by another program is waited for (#1163). The rare "database is locked" (#1029) did
  not show in the version before either: the change is shown to do no harm, not to cure it.
- **Previews from a NAS (#887), now against one at a time for each disk:** a click on a photo
  493 and 523 ms, a page of 30 small pictures 3,940 and 4,217 ms (the middle of all tries), the
  slowest twentieth of the pages 8,846 and 8,689 ms. Waiting in line helps nobody, so #887 is
  closed. Why 30 new pictures take 4 to 9 s is still to find out.

## Left, on purpose

The owner's decision: rare cases wait, the work goes into grouping, auto-select and speed.

- When the drive of the file that stays cannot be read, its copy may still go.
- A damaged list is not set aside and built again by itself.
- When a folder link is changed while the question is open, files can go to another bin than the
  one that was named. Never past a bin without a tick.
- A burst without camera data, or with more than 2 s between two shots, can fall apart when one
  more shot is added (2 of 68 cases tried).
- Photos whose path has more than 259 characters are left out of a scan. They are safe, but
  nothing was seen that tells the user.

## Lessons

- A test that promises "the same to the last bit" missed two of the faults put in on purpose until
  it had pictures at the edge of the limits.
- A test with made-up drives has to say what kind of drive each one is: Windows knows better.
- Two pull requests took the same rule number. Put all of a batch together before the first merge.

## Next

A video and its converted copy in one group (#1125) is on hold. The owner has updated the app and
scanned again: 40,272 files in 109 minutes, of which finding and reading the files took 101.
Every group and mark is the same as before. So the next work is not to read a file again that has
not changed: [unchanged files](2026-12-29-unchanged-files.md). 1,829 groups still need a decision,
1,604 of them only because of photos that differ.
