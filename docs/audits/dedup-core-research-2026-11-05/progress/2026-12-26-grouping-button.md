# The button for the two ways of grouping (2026-12-26)

Second step of `2026-12-26-way-of-grouping.md`: the user can now change the way in the
status strip. A panel shows both ways with the number of groups each one leaves.

Only the groups that differ travel (578 to the stricter way, 737 back, of about 7,400). The
panel reads them as soon as it opens, so the press itself waits for nothing.

Measured in a real browser at 1280 x 800, on a copy of the list of 2026-12-25 (40,241
files), median of 3:

| | time |
|---|---|
| press on "Look-alikes" until it is on the screen | 0.19 s (0.13 to 0.22) |
| Undo | 0.15 s (0.14 to 0.16) |

- The row under the cursor moved by 0 pixels, in three places of the list, there and back.
- 12,576 files were marked before and after.

What a changed list must not do, each with a test: show an older reading over a newer mark,
lose a mark that is made meanwhile, stay in the new way when it was not saved, or keep files
selected that nobody sees.

New lists still open in the way that the scan setting for bursts gives them. Next: scan
always for both ways, and let that setting choose the way a new list starts in.
