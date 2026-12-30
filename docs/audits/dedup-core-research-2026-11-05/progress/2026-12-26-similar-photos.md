# Similar photos have a list of their own (2026-12-26)

Owner decision of 2026-12-26: photos taken at different moments are all kept, and a group
that holds nothing else is not shown for review any more. It goes to a list of its own.

What is open in a group is worked out in `core/services/group_question.py` (`R-REVIEW-10`).

Measured on the list of 2026-12-25 (40,241 files, 7,440 groups):

| | groups |
|---|---|
| need a look before | 1,058 |
| need a look now | 648 |
| moved to **Similar photos** from the review | 410 |
| quiet before, now also under **Similar photos** | 475 |

Two parts of the first draft were changed after a look at the list:

- A file that **Keep best** would mark always stays a question. Without that, smaller
  copies would have left the review unseen.
- A date that differs by a whole number of quarter hours, up to 26 hours, is not another
  moment. In 7 groups the same picture had two dates a time zone apart.

Why the 648 still ask: a photo without a date 289, two photos of the same second 175, an
unproven copy 121, the rest other reasons.

Some files have no capture date of their own, only the date they were written. In the 410
groups that left the review that is so for 10 files in 5 groups: pictures that the camera
put together some 20 to 40 seconds after a burst. They stay like all others.

The browser also gets the saved confirm threshold now. It was worked out but not sent, so
the review always used "high".

Next: grouping again without a new scan (the way of grouping stored in the list file).
