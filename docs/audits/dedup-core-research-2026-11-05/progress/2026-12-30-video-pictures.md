# 2026-12-30: why the last of 30 new pictures took 4 to 9 s

- Counted on the owner's list: 3,298 of 25,173 files in groups have no stored small picture. 3,296
  of them are videos, 2 are GIFs. The scan stores one for every still photo.
- The picture of a video is made when it is shown, by one ffmpeg process each. Two ran at a time,
  so 30 videos were 15 rounds. Each also started a decoder thread per core for one frame.
- Now one thread each, and as many at a time as the computer has cores, six at most (a browser
  asks for six at a time).

Made-up clips, 30 pictures, 4 cores, local disk:

| | before | now |
|---|---|---|
| 4K HEVC, 10 bit | 4.2 s | 1.9 s |
| 1080p H.264 | 1.2 s | 0.5 s |
| Processor time for one, 4K | 0.49 s | 0.23 s |
| Memory for one, 4K | 289 MB | 152 MB |

The pictures are the same byte for byte.

Not measured yet: real clips, and clips on the NAS. If those are still slow, the pictures can be
made ahead in the background.

Also merged: #1168. On the owner's 40,272 files a scan where nothing changed takes 563 s instead of
7,533 s, with the same list. The longest parts left are the score stage (298 s) and finding the
files (175 s, of which 86 s on the local disk).
