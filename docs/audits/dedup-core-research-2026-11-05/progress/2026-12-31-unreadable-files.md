# 2026-12-31 — The result page names the files that could not be read

Agreed by the owner on 2026-12-31. Until now only the log of the scan told of them. On the owner's
library that is 97 files, all with the name of a photo (counted by the local session).

- **Built:** the scan writes path and reason into a table of its own in the list,
  `unreadable_files` (`infrastructure/unreadable_files.py`, not `unread_files`, which is something
  else). The simple way shows their number in one line, and the names when it is pressed
  (`R-CLEAN-4`). They have no row in the list, so nothing can mark, offer or clear them.
- **An older list** has no such table. The page says nothing then, and not 0. After an update the
  line comes with the next search.
- **Two reasons only:** "damaged, or a kind the app does not know" and "could not be opened or read". Of the 97, 81
  do not begin like any picture, and 15 can be opened in part by a lenient reader (local session).
  So the page does not call them worthless, and the scan still does not read half a picture.
- **Every search tries them again,** also when it knows all other files from earlier. A repaired
  file is compared like any other from then on.
- **Not done:** a broken file with two names (hard links) counts twice, as only a file that was read
  is known to be the same one. A damaged video, GIF,
  TIFF or RAW file is not named: the scan compares it by its bytes, as before (#75). The full window does not show the line.
- **Measured here:** with 3,000 such files the window with the names is there in about 0.15 s, and
  draws 13 rows at a time.
- **Open:** a check on the owner's list, where 97 are expected.
