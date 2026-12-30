# 2026-12-30: the last stage of a scan where nothing changed

On the owner's 40,272 files the second scan took 563 s. 298 s of it came after the grouping, for
answers that the scan before had already found.

- 180 s: photos were read for the number of a video in their group, and a video never gets one.
  1,036 photos, 2.3 GB, in every scan. `_read_pictures_wanted` lacked the check that `_numbers`
  has. A test with a Live Photo and a copy of it reads one photo before and none now.
- 110 s: 270 undated, smaller pictures were compared with the kept one in full detail. The answer
  depends on the bytes of the two files only, so it is kept with them (`small_copies` in
  `read_files.sqlite`). Only a finished comparison is an answer, or a
  rule of our own such as "no camera took it": a drive that fails and a decoder without memory
  say the same as a damaged file. Both files are hashed after the
  comparison, so that no answer stands under the name of bytes it is not about.

The memory keeps its recipe: after the update nothing is read again but those 270 pairs, once.

Not measured on the real library yet. Expected there: about 270 s instead of 563 s. Then finding
the files (175 s, of which 86 s on the local disk) and looking which have changed (40 s) are what
is left.
