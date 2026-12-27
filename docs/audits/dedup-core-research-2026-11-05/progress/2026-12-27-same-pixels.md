# The same picture in another file needs no look (2026-12-27)

An online album writes a photo into another file. The scan sees that the two look the same
and cannot prove it, so the group asks for a look.

## What was built

The scan decodes such a pair and compares every pixel. Only equal pixels pass, with the same
way of storing them, the same orientation and the same colours. The kept file must hold
every date, place and maker note of the other, and all that hangs on the picture, such as
the mark of a 360 degree photo. Then it does not matter which of the
two came first: nothing is lost with either.

On the real list of 40,241 files, replayed from the stored facts of the scan. A replay opens no
photo, so the hints on 152 smaller copies were added from the list of the real scan:

| | before | after |
|---|---|---|
| groups to look at, stricter way / wider way | 618 / 589 | 618 / 589 |
| of these settled by the suggestion | 144 / 134 | 154 / 144 |
| suggested deletes | 10,360 | 10,370 |
| suggestions that are gone | | 0 |

The step asks about 60 pairs and takes about 2 seconds of the scan.

## What was tried and dropped: photos that were compressed again

A JPEG keeps every block of 8 by 8 pixels as 64 frequencies, rounded to multiples of a step
that the file states. A file that was saved from another one is off by half a step at most,
and a changed digit is further off. That settled 35 groups, and all 35 show the same picture.
It was dropped, because it does not tell **which of the two is the camera's file**:

- A finer save of a coarse photo fits as well. The app's file is larger, gets the better
  score, and the camera's own would be offered as its copy.
- Asking the same in the other direction works for one save: 23 of the 35 pairs fit in one
  direction only. After two or more saves it fails. A photo saved at quality 80, then 92,
  then 95 fits only in the wrong direction.
- How the kept picture's values spread between the steps of the other file does not separate
  the two directions either: from 0.25 for the right one, up to 0.49 for the wrong one.
- A trace of an earlier, coarser save in the kept file was measured once and overlapped:
  up to 0.79 in files saved once, from 0.50 in the wrong pairs.

So 23 groups that only this would settle keep asking for a look. Anyone who takes this up
again needs evidence from outside of the picture, or a better test for the trace of an
earlier save.
