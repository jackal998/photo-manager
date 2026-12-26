# A list can be grouped in two ways without a new scan (2026-12-26)

Owner request of 2026-12-26: after a first round in one way of grouping, go on with a wider
or a stricter one, without a scan, at once, and without a wrong delete.

The scan already stores both groupings for every file: `content_group_id` (look-alikes) and
`group_id` (look-alikes and bursts). Every look-alike group lies inside one group of the
wider way. So changing the way only changes which column the list is read by. No row
changes, and no mark, lock or answer is lost (`R-REVIEW-11`).

This step is the part below the button: the way is stored in the list file
(`infrastructure/list_settings.py`), and everything that shows, counts, marks or deletes
follows it. The app has no control for it yet, so every list looks as before.

Measured on a copy of the list of 2026-12-25 (40,241 files):

| | look-alikes | look-alikes and bursts |
|---|---|---|
| groups | 7,281 | 7,440 |
| files in groups | 23,649 | 25,242 |
| groups to look at | 681 | 648 |
| groups under **Similar photos** | 514 | 885 |
| read the list | 0.87 s | 0.99 s |

Both ways hold the same 12,576 marks. There and back gives the first view again, and no row
of the file differs.

Four things that had to change with it:

- A marked file can be left alone by the stricter way. Execute would still delete it, so it
  is counted, named before the delete and part of the list that Execute compares.
- "Handled" is kept by file. A group is handled when all its files are; an answer about a
  part is not asked again in the whole.
- The smaller undated copy of `R-SCAN-16` was compared with any larger file of its group.
  In a burst that can be another shot. Now only a file of the same shot counts.
- A burst gives a photo without a copy and its clip two content groups. Read as they are,
  no rule links the two, and a clip that was marked with its photo stays marked when the
  photo is kept. The review of this change found it. `look_alike_group_id` keeps the files
  of one Live Photo together (`scanner/look_alikes.py`); an older list gets it when it opens.

Next: the button with the two ways, then "go on with the wider way" when a round is done.
