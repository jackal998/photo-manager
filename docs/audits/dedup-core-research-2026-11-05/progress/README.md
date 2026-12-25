# Progress notes, one file per pull request

Two sessions work on this project at the same time. When both add a line to the end of
`../STATE.md`, their pull requests conflict every time. So a pull request adds its note
here as a file of its own.

- **Read** `../STATE.md` first, then the files here in the order of their names. Together
  they are the state of the work; a note here is newer than `STATE.md`.
- **Write** `<YYYY-MM-DD>-<topic of the branch>.md` in the pull request that does the work.
  The number of the pull request is not in the name, because it is not known yet. Same
  content as before: what was built, what was measured on what, what was tried and dropped,
  what is still open. No path, host name, folder name or real file name.
- **Correct** a note that has been merged by adding a new one that says so.
- **Fold back** when there are about twenty notes: one pull request that does nothing else
  adds them to the end of `STATE.md` in the order of their names, unchanged, and deletes
  them. Only the session that has no other pull request open on `STATE.md` does it.
