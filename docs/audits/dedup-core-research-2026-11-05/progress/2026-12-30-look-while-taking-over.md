# 2026-12-30: known files are taken over while the server still answers

A scan asks for the size and the dates of each file and then takes over what it knows of those
that have not changed. It did the two one after the other: first all answers of the NAS, then all
of the database. Now the files that are answered are taken over while the next ones are asked for,
50 at a time for each of the eight that ask, and fewer in a small library, so that all eight ask.

Real library, nothing changed, scans in turn (master, branch, branch, master): this step took
25.2 and 27.4 s before and 14.3 and 21.4 s now. The network drive makes the spread; the lists had
no difference by the change.
