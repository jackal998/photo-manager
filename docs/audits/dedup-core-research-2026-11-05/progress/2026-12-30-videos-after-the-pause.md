# 2026-12-30: videos of one recording, after the pause

[#1125](https://github.com/jackal998/photo-manager/pull/1125) waited until a scan no longer
read unchanged files ([#1168](https://github.com/jackal998/photo-manager/pull/1168)). 42
commits of master are merged into it. The grouping is number 26 now, the rule `R-SCAN-27` and
the scenario s93.

What came to master in the meantime would have hidden these groups:

- A group without an unsure photo asks nothing, so a converted video was never shown for a
  decision. When the converter had written the day it ran, the group even went to the photos
  of different moments, where the app suggests to keep all. Now it is always a question.
- The stricter way of grouping splits what a burst or a moved camera joined, and it split
  the two files of one recording as well. They stay together now.

The check that the whole of a group shows one scene (`scanner/one_scene.py`) is not asked for
a video. It has no picture there, and its look at five places says more.

Not measured on real videos in this form yet.
