# 2026-12-30: near shots of one scene that stay apart, and why nothing was changed

Three questions, each measured on the owner's library before anything was built. The answer to
all three was: leave it as it is.

## Are small groups mixed?

Of 200 random groups of 2 to 4 pictures that were joined because they look alike or are a burst,
3 clearly hold another scene and 2 are doubtful, all of them bursts. Of 40 groups of copies, none.
The line set beforehand was 3 %.

## What is missed?

Pairs of groups or single pictures shot at most a minute apart, in no common group, with pHashes
at most 20 bits apart: 2,264. 200 were judged. Weighted, about 870 (+-180) show one scene, about
830 are screens of one app. Nothing is deleted wrongly by it. Where the 870 drop out:

| step | pairs |
|---|---|
| hashes too far apart, never compared | 423 |
| compared, the light does not fit | 219 |
| compared, the edges do not fit | 172 |
| fits, but the groups were not joined (GROUPING 24) | 36 |
| compared, hardly any detail | 21 |

Tried, and not good enough:

- **Small pieces of one picture looked for in the other**, at five sizes and turned upright
  (`votes` in `scripts/research/missed_pairs.py`). On made-up scenes it told 32 of 33 pairs from
  all different ones. On real ones, with 1 different pair let in, it finds 32 of 86, weighted 29 %.
  2.6 s a pair, and 1 of 300 pairs from different days fits by chance: far too many over a library.
- **Other limits for light, edges and detail** (`scripts/research/missed_limits.py`). The best
  sets bring 101 to 141 of the 870 with 0 to 2 different among the judged pairs. On a fresh sample
  of what they would join in the whole library, 14 to 31 % was wrong: a bright spot on black, sea
  and sky of different places, slides in one room. Nearly all of the wrong ones were shot more
  than a day apart.
- **Joining the refused ones.** 1 of 7 judged was another scene.

Limits of (0.6, 0.35, 0.7) were right in 28 of 28 pairs shot within a minute. So time as a
condition would make it good enough, for about 250 pairs of groups. The owner decided on
2026-11-09 that time is no reason to group, except in a burst, and it is not worth asking again.

**Lesson:** a limit set on judged pairs from one minute says nothing about the 54,000 pairs from
other days that the app compares as well. Judge what a rule would let in, not only what it finds.
And set the line for that before looking: the first line, 1 % by chance, was far too loose.

## How long does one wait for the pictures in "Decide one by one"?

`scripts/measure_picture_wait.py` (branch `claude/measure-wait`), 50 groups in each run, 45 of
them on the NAS, from Enter until all pictures are sharp:

| | middle | slowest twentieth | highest |
|---|---|---|---|
| 1.5 s of looking at each group | 55 ms | 86 ms | 96 ms |
| Enter as fast as the app takes it | 59 ms | 1,002 ms | 1,504 ms |
| the same groups again, both ways | 51 ms | 77 ms | 83 ms |

The line was 500 ms for somebody who looks. Reading two groups ahead is enough.
