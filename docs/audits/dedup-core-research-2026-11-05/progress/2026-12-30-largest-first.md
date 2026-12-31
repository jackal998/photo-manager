# 2026-12-30: the largest groups first, and "Leave the rest as is"

The owner has about 400 groups left to look at, and most of what they can free is in a few of them:
4.92 GB in all, 2.91 GB in the 10 largest, 4.17 GB in the 50 largest. The owner said yes to: the
largest first, each with how much it can free at most, and one button that ends it for all
others, with Undo, marking nothing.

**Decide one by one** now goes through the groups by what each can free, and **Leave the rest as is** decides
all that are left in one request (rule `R-REVIEW-13`).

Saving so many groups at once was slow in both halves, each for the same reason: every group was
looked up by going through the whole list.

| | before | after |
|---|---|---|
| server, 400 groups of a list of 40,000 files | 3.55 s | 0.04 s |
| server, 2,000 groups | 18.6 s | 0.16 s |
| window, the click with 7,667 groups left | 6.9 s | 0.25 s |
| window, its Undo | 19.4 s | 0.18 s |

With 408 groups in the list the click and its Undo take about 0.05 s. All on made-up lists in the
cloud; not measured on the owner's list yet.

A review found what the first version got wrong: it sent the marks this window showed, as every
decision does. With a mark changed in another window meanwhile, or one whose answer was lost, "Leave
the rest as is" would have set a delete mark again that the owner had taken away. Now the request only
names the files, and the server leaves every mark and lock as the list file has it.

Tried on a copy of the owner's list (524 groups left): press 0.12 to 0.20 s, Undo 0.13 to 0.21 s, no
mark changed. There the first name of the button, "Keep the rest", turned out to be wrong: 378 files in
those groups are marked already and still go at the next delete, and **Keep all** beside it does take
marks away. The name is **Leave the rest as is** now, and the message says how many stay marked.

Found on the way: in a narrow window the right half of the top bar was cut off at its left edge, and
the bar did not notice, because what sticks out to the left is not in `scrollWidth`.
