# Groups hold together (GROUPING 24)

**Asked by the owner after trying the first version:** groups with 5 or more photos (Live
Photo clips not counted) often hold what belongs to different groups. This is where the
trust in the app comes from.

## What was wrong

Looked at all 181 groups of the real library with 5 or more different pictures (40,241
files, 7,440 groups). Groups made by content alone were nearly all right. The mixed ones came
from links between single pictures: a burst (each shot at most 2 s after the last) and a
camera that moved a little. Each link was right, and the chain of them was not: a walk with
a shot every second, a sea view that resembles one of years later.

## What was built

A link now only proposes to join two groups. They are joined, best fit first, when every
part of the one (pictures that content had put together) fits every part of the other
(`scanner/one_scene.py`, rule `R-SCAN-23`). Neighbours in a burst, and all shots of a burst
with at most 4 parts, may be joined whatever they show. Other shots of a burst must fit half
as well as a moved camera needs, and the rest as well as that.

## Measured on the same library, without its photos (`scripts/scan_replay.py`)

| | GROUPING 23 | GROUPING 24 |
|---|---|---|
| Groups | 7,440 | 7,606 |
| Groups with 5 or more different pictures | 181 | 146 |
| Groups split | | 72 |
| Files left without a group | | 48 |
| Delete marks | 12,588 | 12,588, the same files |
| What **Keep best** would mark | 10,218 | 10,218, the same files |
| Time of the grouping step | 71 s | 78 s |

The worst cases, made up: a burst of 1,000 shots that the hashes do not group takes 8 s, and
400 look-alikes outside a burst 10 s (before: 8 s). It can be stopped. At most 8 parts of a
group are compared, and what was found is asked again only when its turn comes.

A review of the first version found, and tests now pin: frames of a long burst lost their
"keep all" when the burst fell into short groups; the clip of a Live Photo kept its group from
any later join; copies of an odd shot ended a burst.

## Tried and dropped

- A limit for each link alone: pairs in small groups with a low fit are mostly one scene
  with the phone turned.
- No exception for short bursts: 26 more groups were split, and all that were looked at
  showed one scene.
- Joining neighbours before look-alikes: the floor, shot by accident at the end, took the
  last portrait with it.

## Still open

- Photos of one device screen on many days, and slides shot from one seat, still share
  groups: the frame around them is the same and fills most of the picture.
- A few long pans are cut where the views still overlap a little.
- Lists made before keep their groups until the next scan.
