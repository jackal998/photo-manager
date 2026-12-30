# 2026-12-30: a warning of exiftool no longer costs the metadata of a file

Found on the owner's computer while scans were compared: two PNG files had no number of tags and
were read again in every scan. exiftool warns about them on its error channel with `[minor]`. That
text was put behind the answer, and the answer was cut at the last `]`: it could not be read, and
the file counted as one that exiftool did not answer for. A warning that came late stood behind
the answer for the next file instead.

The error channel is no longer read at all: nothing used it. With a PNG that has something behind
its end, exiftool 12.76 lost 20 of 20 answers before and none now.

`HASH_RECIPE_VERSION` stays: a lost answer was never kept, so these files are read again anyway.
