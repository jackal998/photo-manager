# 2026-12-30: the last steps of a scan ask nothing twice

A scan of the owner's 40,272 files in which nothing changed takes 63 s after the work on the
scenes. Two of its last steps did something whose answer was known:

- 4.3 s: is the small picture of each grouped photo in the cache of the review? It asked the disk
  twice for each picture and the drive once for each folder, one after the other, and saved none.
  Now the cache is listed once, and the folders are asked for 50 at a time.
- 2.1 s: 59 photos were compared with the kept file pixel by pixel. The answer depends on the
  bytes of the two files only, so it is kept with them, as for the smaller copies
  (`same_pixels` in `read_files.sqlite`). A file that cannot be decoded gives no answer and is
  asked about again: a drive that failed for a moment says the same. Before a known answer is
  used, both files are looked at: one that was saved again while the scan runs is compared anew.
  A review found that gap; the smaller copies had it as well.

Everything else between the grouping and the list is computing: 4 s for 40,000 made-up rows,
spread over many small steps. It is left as it is.

Not measured on the real library yet. On Linux with a quick disk the first point costs 0.2 s
instead of saving any, as all looks at the disk together take less than that.
