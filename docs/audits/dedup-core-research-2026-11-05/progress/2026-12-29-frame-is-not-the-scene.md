# What is around a picture is not the picture (GROUPING 25)

**Asked by the owner:** split the largest groups with unrelated pictures, by a rule that is
general and not made for these groups. It closes the first point under "Still open" of
[the note before this one](2026-12-28-groups-hold-together.md).

## What was wrong

Looked at all 146 groups with 5 or more different pictures. Nearly all are right. The mixed
ones have one thing in common: **the same frame around different pictures**. Pages of one
screen on many days (146 and 62 pictures), slides shot from one seat (11 groups), the sea at
different times, a wall seen from a moving bus. The hashes, and the comparison for a moved
camera, weigh strong edges most, and the strong edges are the frame.

The largest group of all (277 pictures) is right: a time-lapse of one city from one spot,
from dusk to night.

## What was built

A second question for shots known to be more than a minute apart: the picture is cut into
cells, every cell with some detail counts the same, and 70 % of them must look alike in both
(`shared_detail`, rule `R-SCAN-24`). It is asked for look-alikes and for joined groups.

The limit comes from groups that a moved camera had joined, looked at one by one: later than a
minute, 21 of 25 mixed groups lay below it and all 23 right ones above. Within a minute the
two overlap, because people move, so nothing changes there. The look-alikes had no part in
finding the limit.

## Measured on the same library, without its photos (`scripts/scan_replay.py`)

| | GROUPING 24 | GROUPING 25 |
|---|---|---|
| Groups | 7,606 | 7,618 |
| Groups with 5 or more different pictures | 146 | 140 |
| Groups split | | 34 |
| Files that leave their group for none | | 35 |
| The two groups of screen pages | 146, 62 | 112 + 30 + 4 single or pairs, 34 + 28 |
| Delete marks | 12,588 | 12,588, the same files |
| What **Keep best** would mark | 10,218 | 10,218, the same files |
| Time of the grouping step | 59 s | 57 s |

Worst case, made up: 600 pictures of one smooth view with other fine detail, one a day, take 15 s
(before: 6 s, in one group). It grows with the number of pictures, not with its square, and can be
stopped.

All were looked at. In 26 of them different pictures are apart now. Eight could as well have
stayed together: a monument with and without a person in front of it, fields shot a quarter of
an hour apart, one room on two days, the wing of a plane half an hour later, one small object
turned a little, two small groups of one page of the screen, and four screens of one app that
are not PNG files (screens saved as PNG are not asked).

## Tried and dropped

- Asking also within a minute: right groups fall apart, because people turn and move.
- Not counting time zones: two shots in a row were split when one file tells the local time
  and the other one that of Greenwich (6 groups).

A review found, and tests now pin: every refused pair was compared once more (60 s for the 600
pictures above), and a copy without a date or a camera changed a long burst. It also found that a
proven copy in a burst can get its delete mark when the burst is split by this rule; the picture
itself stays, so this is right. It does not happen in the library.

A second review, with 14,500 made-up libraries, found no new delete mark with the default rules,
and three faults that are now fixed and pinned: a copy with a rewritten date split a series (25 of
25 drawn ones), one more shot minutes later split a burst (7 of 75), and with "similar photos may
be marked" on, frames of a split burst could be marked. The table above is from before these fixes.

## Still open

- Shots of one minute that are no burst (more than 2 s apart, or no camera in the files) can
  still part when one more shot follows minutes later: 2 of 68 drawn series.
- One look-alike without a date, or one PNG, still joins groups that this rule keeps apart.
- Some true pairs shot minutes apart are split now: a page turned by 3 degrees, a copy with black
  bars, a picture far too bright. This costs cleaning, never a file.

- Slides with little on them agree in too many cells. Three groups of one lecture still hold
  two or three different slides. A stricter limit would split right groups.
- Lists made before keep their groups until the next scan.
