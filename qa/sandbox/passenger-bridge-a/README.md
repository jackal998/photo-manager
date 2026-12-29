# passenger-bridge fixture

Three drawn pictures for [`s65_passenger_bridge`](../../web/scenarios/s65_passenger_bridge.py):
a red balloon that drifts over misty hills. Made by `make_passenger_bridge` in
[`scripts/make_qa_sandbox.py`](../../../scripts/make_qa_sandbox.py), like the other fixtures here,
and committed like them. No photo and no EXIF.

They show the [#538](https://github.com/jackal998/photo-manager/issues/538) "passenger":
`scene_bridge` is a near-duplicate of both others, and those two are not near-duplicates of each
other. So one group holds two files that stay. One is the Ref, the other one is shown with a star.

| File | Balloon | Scan source | In the app |
|---|---|---|---|
| `passenger-bridge-a/scene_left.jpg` | left | first | UNDATED, `★ 99%`: the passenger |
| `passenger-bridge-a/scene_right.jpg` | right | first | UNDATED, Ref: it is the largest file |
| `passenger-bridge-b/scene_bridge.jpg` | between | second | REVIEW_DUPLICATE, `99%` |

## Distances

Two pictures are near-duplicates when pHash and dHash are both at most 10 bits apart.

| Pair | pHash | dHash |
|---|---|---|
| left, bridge | 8 | 3 |
| bridge, right | 8 | 3 |
| left, right | 16 | 4 |

A pHash distance between these pictures is always even, so 8 is one step from the limit and 16 is
three steps beyond it. The parameters were chosen so that no pHash bit is near its turning point:
other JPEG qualities (75 to 97), no colour subsampling, noise of 3 levels, another brightness or
contrast and other ways to scale down all gave the same pHash distances, and a dHash distance of at
most 6.

## Only the bridge may join them

The scan also joins two shots of one scene with the camera moved a little (GROUPING 22), and asks
that for every pair with a pHash 12 to 16 apart. It must not join left and right, or the scenario
passes without the bridge. That rule needs detail on at least 64 cells of a picture. The soft hills
hold hardly any, and the balloon is one spot: about 24 cells.

## Earlier tries

Two other made-up ways failed ([#544](https://github.com/jackal998/photo-manager/issues/544)): a
blend of two pictures failed the dHash gate ([#524](https://github.com/jackal998/photo-manager/issues/524)), because it
takes the dHash of the stronger one, and a pan missed the narrow window of both hashes. A small
thing that moves in a still scene changes the finer pHash bits step by step and leaves the dHash
nearly alone.
