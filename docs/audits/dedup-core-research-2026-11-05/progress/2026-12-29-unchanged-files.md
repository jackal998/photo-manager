# Unchanged files are not read again

Rules: `R-SCAN-26`, `R-DELETE-3`. The owner chose this on 2026-12-29, with a switch to read every
file and a check before a delete. Groups and marks have to be those of a full scan.

## What tells that a file has not changed

Size and date are not enough: a program that writes a rating into free space of a photo can put
the old date back. File systems note a second time themselves, whenever anything about the file
changes. Looked at on the owner's computer, 3,000 files of each place, only reading:

| | Local disks | Two NAS shares |
|---|---|---|
| The five values are the same when asked again | 600 of 600 | 600 of 600 |
| Time to ask 3,000 files | 0.3 s | 4.2 to 4.3 s |
| The second time is more than a copy of the date | yes | **no: equal in 4,000 of 4,000** |
| One byte changed in place, old date put back | noticed | **not noticed** |
| Replaced by another file of the same size and date | noticed | noticed, by its number |

So on such a NAS one kind of change goes unnoticed by a scan. It is the reason for `R-DELETE-3`.
A drive is not judged as a whole: each file whose two times are the same counts as "not sure".
That includes many local files that were written once; reading them costs little there.

## Not kept, or not trusted

- Anything that is decided: groups, marks, what is a copy. Only what was read from one file.
- A photo without one of its small pictures, a file that exiftool did not answer for, and one that
  changed within ten seconds before it was read.
- Files on FAT and exFAT, whose numbers are not stable either.
- What was read with another version of Pillow, libheif, LibRaw and so on. exiftool is left out on
  purpose: it updates itself every few weeks, and each time would cost a full scan.

## What an independent review found, all fixed

- Execute read the best photo of the group before a delete, not the one that the file is a copy
  of. With the copy damaged and a better shot beside it, the last good one went.
- One bad moment was kept for good: exiftool that opens a file and cannot read it, and a RAW
  whose decoder fails. Both count as not read now.
- A digit that a disk changes is still a digit. Each value has a checksum now.
- During a read of minutes the file that stays could go. Both are looked at again after it.
- Before each delete the rest of the list was walked: 22 s for 15,000 files, now nothing.

Thirteen of its eighteen faults, put in on purpose, went unnoticed by the tests. Those that can
cost a photo or change a list have a test now.

## Measured with made-up files

40,000 files: 906 MB, 10 s to save, 10 s to take over. Not measured on the real library yet.
258 rounds of random changes (copies, new names, edits, swaps, other settings, overlapping
sources), each scanned with and without what was kept: every list was the same.

## Left

- The comparison of small copies takes 113 s in every scan, the similarity of new pairs up to 294 s
  the first time.
