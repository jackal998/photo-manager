# A copy that an app handed out without its attachments (2026-12-26)

Some apps pass the compressed picture of a photo on as it is and drop what hangs on it: the
maker note, the date, the HDR layer behind the picture with the segments that point to it. The
fingerprint counted the note and those segments as part of the picture, so the copy matched
nothing and its group asked for a look.

They count one way now, as what follows a JPEG picture already did: the kept file must hold
them too. The copy without them can go for the full file. The full file can never go for the
copy. A file that names no colour space counts as sRGB, which is how it is shown.

Measured on the real list of 40,241 files. The scan was replayed from its stored facts, and
the fingerprints of 5,279 photos in the groups in question were read again.

| | before | after |
|---|---|---|
| suggested deletes | 12,576 | 12,586 |
| no longer suggested | | 0 |
| groups to look at, stricter way | 681 | 679 |
| groups to look at, wider way | 648 | 646 |

All 10 new suggestions were checked without the fingerprint, by decoding the files: a file
stays that has the same pixels, colour profile and orientation, is larger, and holds the date.

The gain is small in this list. Eight of the ten groups still hold another file without a date.

A first idea was dropped after a measurement: letting the complete file rank above a stripped
one. In this list the complete file always ranked first already.
