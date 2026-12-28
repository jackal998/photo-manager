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
| Groups | 7,606 | 7,619 |
| Groups with 5 or more different pictures | 146 | 140 |
| Groups split | | 36 |
| Files left without a group | | 36 |
| The two groups of screen pages | 146, 62 | 112 + 30 + 4 single or pairs, 34 + 28 |
| Delete marks | 12,588 | 12,588, the same files |
| What **Keep best** would mark | 10,218 | 10,218, the same files |
| Time of the grouping step | 59 s | 57 s |

All 36 were looked at. In 28 of them different pictures are apart now. Eight could as well have
stayed together: a monument with and without a person in front of it, fields shot a quarter of
an hour apart, one room on two days, the wing of a plane half an hour later, one small object
turned a little, two small groups of one page of the screen, and four screens of one app that
are not PNG files (screens saved as PNG are not asked).

## Tried and dropped

- Asking also within a minute: right groups fall apart, because people turn and move.
- Not counting time zones: two shots in a row were split when one file tells the local time
  and the other one that of Greenwich (6 groups).

## Still open

- Slides with little on them agree in too many cells. Three groups of one lecture still hold
  two or three different slides. A stricter limit would split right groups.
- Lists made before keep their groups until the next scan.
