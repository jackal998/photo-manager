# 2026-12-30: a video with other notes is a copy

The test of [#1125](https://github.com/jackal998/photo-manager/pull/1125) on a real library
showed what its pairs of videos are. Of 353 pairs, 338 differ by a few kB, and in a sample of
20 the sound and the picture were the same to the last byte: a tool had written dates into one
of the two. The app had known that all along. `scanner/movie_digest.py` gives both files one
fingerprint (23 of 24 in another sample), but the scan used it only to check a copy that it
had found in another way, and nothing finds two such videos.

Now an equal fingerprint is a reason of its own (GROUPING 26, `R-SCAN-28`). It needs no ffmpeg
and reads no video in full, and it answers what would have been 338 questions to the user.

An independent review found what that makes possible: the scan knows of the notes only what it
can read, and a video with chapters, a cover or a 360 degree mark was marked in favour of one
with a rating. So the notes of these few videos are read once (`scanner/movie_notes.py`), and
everything that is not understood must be in the file that stays, too.

The 24th pair showed a gap. exiftool puts XMP into a box of its own (`uuid`) in an MP4, and
the fingerprint took that box for a part of the film. In a MOV it goes into the notes. It
counts as notes in both now, when nothing but plain notes stands in it. Any other `uuid` box
still counts as film. `HASH_RECIPE_VERSION` stays, because an old fingerprint can only
miss such a pair, and reading all videos again takes longer than that is worth.

What #1125 adds is smaller for it: about 15 pairs of that library are real conversions.

Not measured on real videos in this form yet.
