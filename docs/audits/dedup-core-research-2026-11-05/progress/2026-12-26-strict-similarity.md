# A similarity number in every look-alike group (2026-12-26)

Fourth step of `2026-12-26-way-of-grouping.md`. In the stricter way a part of a burst has its
own Ref, but the scan had measured its files against the Ref of the whole burst. A number is
only shown against the Ref on the screen, so such a part showed dashes: 3,348 files in the
real list of 40,241.

The scan now also measures the files of such a part against the part's own Ref and stores that
in `look_alike_similarity`. A part that has the Ref of the whole burst needs no number of its
own. The signatures are read once for both, so the step reads no thumbnail twice. Only those of
the two Refs are kept, so a long burst needs no more memory than a short one.

Measured on a real test set of 574 files with bursts, scanned with this change:

| in the stricter way | without the new number | with it |
|---|---|---|
| files in groups | 540 | 540 |
| files that show a dash | 43 | 30 |
| of these, videos | 30 | 30 |

Videos are never measured, so every picture has a number now. No number that was shown before
has changed.

A list of an older version keeps its dashes until the next scan. The real list has not been
scanned again with this change.
