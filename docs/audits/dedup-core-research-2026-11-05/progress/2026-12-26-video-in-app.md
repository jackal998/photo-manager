# Videos of one recording are one group: in the app (2026-12-26)

The comparison of [2026-12-25](2026-12-25-video-compare.md), limits unchanged, is part of
the scan (GROUPING 24, `R-SCAN-20`).

- **Decoder:** the ffmpeg that the packaged app has already. No new dependency.
- **Only joins:** like a burst. No verdict, no delete mark by the scan or by Keep best.
- **Clips of Live Photos are not read.** They follow their photo, and could otherwise pull
  the groups of two photos together. So a converted copy of such a clip is not found.
- **One ffmpeg run for each place, not one for all five:** a 4K 10-bit HEVC video then
  takes 285 MB instead of 1,220 MB, in the same time (two threads). At most four at a time.
- **Kept for the next scan** by content, some 50 KB a video.
- **The Ref:** the scan knows no frame size of a video, so two files with equal names and
  dates had equal scores, and the first by name was the Ref, also when it was the small
  one. The size of the file now counts among the files of one recording.

The code of the app on the made-up videos of the research, with ffmpeg 6.1: 840 of 840
copies and 8 of 8 turned ones found; none of 316 second takes, 57,851 pairs of other
scenes and 510 cut copies joined. The 160 files with the crop cases gave the same with
ffmpeg 8.1, which crops by itself unless told not to.

**Not known yet:** what it does on a real library, and how long the first scan takes there.
