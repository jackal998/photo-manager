# The simple cleanup, and what the marks are worth (2026-12-27)

The owner confirmed who the app is for: people who want their space back and do not want to know
about any technical setting. The review window asks too much of them. So the app now opens on a
page that asks only where to look, says what can go, and clears it after one question. The full
window is one press away and has not changed. Bursts and look-alikes stay; a choice to keep only
the best one is not in this version.

## The scan says which file a copy is a copy of

Until now a list held only a mark. Which file stays was guessed from the group afterwards, and
in a group of screenshots the guess can be wrong. The scan compares the two files, so it writes
the pair down, with the kind: the same file, the same photo, a smaller copy. The simple cleanup
uses nothing else, and looks at both files on the disk again right before one goes.

Replayed from the stored facts of the real list, 40,241 files:

| | |
|---|---|
| marked files | 12,535 |
| without a file that stays | 0 |
| whose file that stays goes too, or has fewer pixels | 0 |
| space | 142.6 GB |
| time to answer | 1.2 s |

The facts are older than two later rules, so 62 marks of today's scan are missing here; `master`
gives the same 12,535 on them (`compare --same`). A replay opens no photo, so the kind "smaller
copy" is only proven on made-up photos, in `tests/test_cleaning.py` and s91.

## The owner looked at the marks

- 184 pairs of a file that would go and the file that stays: all 184 right.
- 40 groups, "do these belong together": 30 as the scan has them. Five measures were tried on the
  ten others. None was better than today's rules without breaking others, so grouping is unchanged.
- The worry that many small pictures are thumbnails made by the NAS: of 209 smaller copies, 146
  are downloads from an online album, 31 were recovered by a tool that names them by number, 30
  are JPEG versions of a PNG or HEIC, 2 are something else. None is a thumbnail of the NAS, so no
  filter is needed. The folders in which a NAS keeps its thumbnails are skipped by a scan as well
  (#1144).

## Two reviews, and what they changed

Two reviewers who had not seen the work looked for a way to lose a photo, and for a page that says
something untrue. Fixed, each with a test:

- A file that was refused kept the delete mark of the scan, so a later Execute would have deleted
  the last copy. A clearing now sets no marks and takes this one away.
- "Unchanged" meant the same size. A file with another date is now read again.
- The user agreed to a number of files; now it is these files and these drives. A decision in the
  full window during a clearing counts, and so does a new scan.
- A stick with a folder `#recycle`, a file larger than the bin and a policy that turns the bins off
  were all shown as "goes to the Recycle Bin".
- A Live Photo could lose its clip.
- Stop pressed while "Keep this one too" was being saved was ignored; that answer was lost when the
  page was closed at once; after a clearing the page of another open list could come up.

Clearing 3,000 files takes 10 s, about 3 ms each, with files on a local disk.

## No name is lost with a copy

Measured by the local session on the real list: no picture, date or place is lost with a copy, but
names and folders are, and for 2,256 photos the folder of a copy that goes says something that the
other folder does not. Which name is "better" is not decided by the app. Every file that goes is
written down instead, with the one that stays (`R-DELETE-2`, `docs/deleted-files.md`). It costs no
time that can be measured: 3,000 files in 9.7 s, as before.

What people wrote into a file, such as a rating or a caption, can still differ between the two.
That becomes a rule of the scan, in a pull request of its own.

## Open

- A NAS whose recycle bin was turned off but that still has its old `#recycle` folder is told as one
  with a bin. Windows does not say which it is.

- A NAS switched off between the question and the clearing: its files stay, and the page says so
  only at the end.
- The computer can go to sleep during a long search.
