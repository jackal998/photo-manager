# The camera's own file is not suspicious (2026-12-27)

The score took a shot date equal to the file time as a sign that the date was guessed, and
gave it 0.3 instead of 1.0. The scan never takes it from the file system: `shot_date` is only
read from the file's own metadata. A camera writes its file the moment it takes the photo, so the rule hit the
originals: 10,225 of the 25,242 grouped files in the real list.

An online album had saved many photos again: coarser, smaller, with the date in UTC. The date
in UTC no longer equalled the file time, so the album's copy kept its full points and ranked
above the camera's file.

A date equal to the file time now counts in full when another copy of the picture confirms it:
the same moment, in any time zone, and no copy that is older. A copy that is dated at its own
saving confirms nothing; it may be the same edit, stored twice. Else the date counts 0.3 as
before. An app that saves an edit may write the moment of saving into the date, and that edit
must not rank above the original.

Earlier versions of this change were too generous, and an independent review found it: they let
such an edit win over a dated original, and then over an undated one. Keep best would have
marked the original.

Measured on the real list of 40,241 files, replayed from the scan's stored facts:

| | before | after |
|---|---|---|
| suggested deletes | 10,159 | 10,208 |
| newly suggested | | 52 |
| no longer suggested | | 3 |
| groups to look at, stricter way | 618 | 618 |
| groups to look at, wider way | 589 | 589 |

Another file ranks first in 98 of 8,828 pictures. In 78 of them both files are JPEGs with
other bytes; their headers were read, and the file that moved up is never the coarser one.

Of 66 pairs of one picture saved at two JPEG qualities, the coarser file ranked first in 31
before and in 7 now. Those 7 are open.

All 52 new suggestions were checked on the files, without the app's fingerprint: in every
case a file stays that has the same bytes (14) or the same decoded pixels, size, orientation
and colour profile (38), is not smaller, and holds the date and the place.

Known limit: an edit saved a whole quarter of an hour after the shot, to within two seconds, looks
like the photo in another time zone.

A list made before this change keeps its scores until the next scan.
