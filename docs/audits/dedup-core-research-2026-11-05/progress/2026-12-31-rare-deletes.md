# 2026-12-31: deleting where it can go wrong, on a real Windows

The owner agreed on 2026-12-29 to test the rare cases of deleting before the next release.
`qa/windows/rare_deletes.py` does it on a Windows runner of GitHub, with made-up photos and
disks made for it. The lines to pass are at its top and were pushed before the first run.

The runner has administrator rights. It can make disks, shares, links and SUBST letters. It cannot
make a removable drive.

| case | without the tick | after it |
|---|---|---|
| a bin of 10 MB with 1 MB in it; 5 files of 3 MB and one of 12 MB | 2 went to it, 4 stayed | emptied: the other 3 went, the one of 12 MB stayed |
| a disk whose bin is off | 3 stayed | 3 gone for good |
| a SUBST letter | 3 stayed | 3 gone for good |
| a folder that leads to another disk | 3 went to the bin of that disk | |
| a folder that leads to a disk whose bin is off | 3 stayed | 3 gone for good |
| a share, by its name and by a letter | 6 stayed | 6 gone for good |
| a disk with 100 files taken away after about 10 | the others stayed | plugged in again: all of them went, but see below |

The same with Execute and with the simple cleanup. In all of them no file was lost without its tick, and
the list, the delete log and the record of deleted files said what was on the disk. No
answer took longer than 0.02 s, no run longer than 3 s.

**One line is not always met.** In two of the first eight runs with the disk taken away the page said
something wrong about it. Nothing was lost, and the list and the log named the right files.

- One run called 10 files "not found" that were still on the disk. They stayed marked and went the next
  time. For a moment Windows no longer knows the files and still knows the drive.
- One run called one file "gone for good" that was in the bin. The disk went right after Windows had moved that
  file, so Windows could not tell where it lies, and `infrastructure/to_bin.py` takes that for a loss. The app
  then deletes nothing more on that drive until it is opened again. The delete log gives the wrong reason too.

Both err to the careful side, so the app is as it was. The test names them when they happen.

**Does the test notice a loss?** Three times the app was broken on purpose, for one run:

- It took every disk for one with a bin, and `to_bin` refused nothing: 3 files lost, and reported.
- Only the first of the two: Windows was asked at the last moment, and every file stayed.
- It took the small bin for a thousand times larger. The simple cleanup lost 3 files and the older file in
  the bin: Windows made room at once by deleting what lay there longest. Execute lost
  the file of 12 MB, said so, and stopped.

So the look at the room before each file is needed: Windows says nothing when it empties a bin that is too full.

Still open: a real stick and a real NAS that goes off, on the owner's computer.
