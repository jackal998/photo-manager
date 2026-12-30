# When the stricter round is done, go on with the wider one (2026-12-26)

Fifth step of `2026-12-26-way-of-grouping.md`, and the last part of the owner's request: after
a first round in one way of grouping, go on in a wider one without a scan.

The first design had a button "N more groups to look at". Measured on a copy of the real list
of 40,241 files in which every strict group was decided, that button would never show:

| after the strict round | look-alikes | look-alikes and bursts |
|---|---|---|
| groups to look at | 0 | 0 |
| handled | 735 | 612 |
| under **Similar photos** | 512 | 940 |

What the wider way adds are photos of other moments of a burst. They look different, so the
app asks nothing about them. But 572 of those 940 groups are new: only the wider way brings
their photos together, so that they can be compared. The design was asked again and ruled:
say first that the work is done, then offer those groups as a step that can be left out.

- The page at the end and the empty list offer it. It opens the first new group in "Decide one
  by one"; nothing is marked by the change, and the suggestion is to keep all.
- Marks of the first round stay: Enter in such a group is "Done, as marked".
- Undo leads back until something is decided.
- The first button stays for a list where the wider way does ask something.

In the browser on that copy: the button is there after 13 ms, the first new group 143 ms after
the click, the page again 272 ms after Undo.

A still wider level (photos that only look roughly alike) needs other candidates at scan time
and a measured precision first. It is not started.
