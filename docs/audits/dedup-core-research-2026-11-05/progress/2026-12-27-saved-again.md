# A photo saved again needs no look (2026-12-27)

An online album or an app saves a photo again: the same size, stronger compressed. The scan
sees that the two look the same and cannot prove it, so the group asks for a look. Comparing
the pixels does not settle it: the limit would have to be wide enough for strong compression,
and then a changed digit fits in as well.

A JPEG keeps every block of 8 by 8 pixels as 64 frequencies, rounded to multiples of a step
that the file states. A file that was saved from another one is off by half a step at most.
So the measure is how far the worst block lies beyond half a step, in levels of 255. It needs
no tolerance for the quality, and it works one way only: it tells which file came first.

Made pictures (brightness, then colour):

| | brightness | colour |
|---|---|---|
| saved again, quality 60 to 95, all three colour samplings | 0.01 to 0.36 | up to 0.40 |
| one changed digit, contrast 15 | from 1.15 | |
| one changed digit, contrast 25, 14 px, quality 20 to 95 | from 2.05 | |
| the same at quality 10 | from 1.28 | |
| a mark of 14 px that differs only in colour, by 30 levels | | from 4.86 |
| the same by 15 levels, hardly visible | | from 1.27 |

The limits are 1.0 for brightness and 2.0 for colour. The first was fixed on made pictures
before it was used on real ones.

Real pictures: of 450 other look-alike pairs 385 could be judged and 3 passed. Two of these
have the same pixels; nothing in the third contradicts the result.

On the real list of 40,241 files, replayed from the stored facts of the scan:

| | before | after |
|---|---|---|
| groups to look at, stricter way / wider way | 618 / 589 | 618 / 589 |
| of these settled by the suggestion | 0 | 35 |
| suggested deletes | 10,208 | 10,243 |
| suggestions that are gone | | 0 |

All 35 were looked at beside the kept file and the enlarged difference: 35 show the same
picture. The step reads 87 pairs and takes about 20 seconds of the scan.

Asking about files that are merely similar as well was tried: 592 more pairs and 100 more
seconds for one more file. It was left out.

Known limits. A save cuts off what is darker than black or brighter than white, and then the
steps cannot be read back: letters right on pure white fail at a low quality. This stopped 4
real pairs. The colour limit stopped 7. All of them ask for a look, as before. When a side is no multiple of 8
pixels, the last few rows or columns do not fill a block and are not compared.
