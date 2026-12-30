# 2026-12-30: pictures are laid over each other once

A profile of the grouping of 40,241 files (stored facts, master at #1171) said where its time
goes: `_moved_edges` took 47 of 94.5 s with the profiler on. It asks whether two pictures show one
scene with the camera moved a little, for some 80,000 comparisons, and in a library in which
nothing changed they are the same comparisons as the day before.

The four numbers behind it (light, edges, whether there is detail, shared detail) are now kept in
`read_files.sqlite` by the content of both pictures. They are the numbers themselves and not the
answers, so the limits in `scanner/camera_moved.py` and `scanner/one_scene.py` stay free to move,
and they are not rounded, so the groups are the same. The small grey picture is read from the
temporary file only when a number is missing.

On made-up pictures, 38,000 pairs: 5.6 s, and 0.7 s when they are known, with loading and saving.
A review found one way to another list: the numbers were kept by the SHA-256 of the file, and
one RAW can give two grey pictures (its preview could not be read once). They are kept by a hash
of the grey picture now. It also found that the last two pictures compared held all numbers in
memory after the scan, and that a library ten times larger makes a hundred times the pairs by
chance. No more than a million numbers are kept now (50 MB, 3 s to load).

Not measured on the real library yet.
