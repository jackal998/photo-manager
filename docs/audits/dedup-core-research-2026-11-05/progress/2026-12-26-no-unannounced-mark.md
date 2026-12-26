# No delete mark that no message told of

- **The answer of Execute no longer hides a mark that was saved while it was on its way
  (`R-REVIEW-2`).** Found by the random users (seed 5010441): a delete mark came up without a
  message or an Undo. Execute does not wait in the row of writes, and the list in its answer
  replaced the one on the screen. A mark that was saved after that list was made left the
  screen; when the read after it failed as well, it came up again only with a later press, after
  its message had gone. In the same way a delete mark that the user had taken off came back.
- The mark in the file was always the one that the user had pressed. Execute would not have
  deleted such a file unseen: the server refuses when its list is not the list on the screen
  (`R-EXEC-3`).
- Now, when another write or read of the list ran next to Execute, its answer only takes the
  deleted and skipped files off the screen, and the list is read again.
- **Keep best goes only by a suggestion for exactly the files in the group (`R-REVIEW-8`).** The
  review of the change above found that the files that stayed kept their old suggestions, so
  Keep best could mark every file of a group. Now a group whose files the window has changed
  itself has no suggestion until the server gives one for exactly these files, and Keep best
  never leaves a group with every file marked. The second half also closes an older fault: the
  best copy was locked and marked for delete, and the button marked all the others.
- Together with the rule for clips (`R-REVIEW-7`) two more ways were found by the random users,
  both older than this work:
  - A decision for a group was told as "not saved" although one of its delete marks was in the
    list (seed 61001991). It takes three things at once: its answer got lost, a later press on
    the same file was not saved either, and another window had marked another file of the group.
    It is told as "not known" now.
  - A press on a file of a Live Photo has the list read first when that is in doubt. When this
    read failed, the press left the screen, an older delete mark was back, and nothing was said
    until one more read had its answer (seed 8302204). It is told at once now.
- Still open, and it deletes less, not more: with Keep best, Undo, Keep best and Undo pressed
  faster than the first answer comes, the last Undo does not know the mark that the best copy
  (or a clip) had before. A delete mark that the user had set himself is gone then, and nobody
  says so (seeds 10103536 and 8100279). The file stays.
- Still open, and it can leave a delete mark (seed 830010677; older than this work): Keep best
  loses its answer, the user takes it back, presses the lock of one of its files, and opens
  another list. The Undo leaves that file alone, because he has pressed on it since. The words
  "1 left" are only said while the list is open. The mark and the lock are both on the screen
  when he opens the list again, and Execute asks about a locked file by name. It would not ask
  if he had pressed unlock.
- The random user of seed 8301457 is told off for nothing: a skipped photo came back with its
  mark for Skip next to a copy whose clip is marked. Execute leaves such a clip by its own rule.
- The Undo of Skip now that brought a clip back with its delete mark, found here first, was
  closed with the rule for clips.
