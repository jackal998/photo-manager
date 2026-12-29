# Finding the files

Measured by the owner's computer while it was busy, so at most this: 214 s for 13,556 files on a
local disk, 311 s for 19,933 and 334 s for 6,882 on the NAS.

The code asked the disk whether each entry is a file, and for each file whether it or any folder
above it is a link. The listing of a folder has told that already. A made-up tree of 1,854 photos
and 60 links: 60,371 questions before, 1 now, and the same records in the same order.

What stays: every file but JPEG and video is opened for its first bytes, because some have the
wrong ending. Now eight at a time for each source. Not measured on the real folders yet.
