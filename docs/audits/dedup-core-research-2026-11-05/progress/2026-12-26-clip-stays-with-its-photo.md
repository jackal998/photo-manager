# A clip stays when its photo could not be deleted

- Closes the first gap that `STATE.md` names under "Not covered" for the clips: a photo that
  Execute could not delete lost its clip. The clip was marked by the app, not by the user, so
  a failed delete cost a clip that nobody had chosen.
- **Execute** now takes a clip straight after the last photo of its Live Photo. When a photo
  beside it was to go and did not (in use, outside the scanned folders, locked or kept
  meanwhile), the clip stays too, with its mark, and the dialog says why. The last clip also
  stays for a copy in another folder that could not be deleted. The next Execute tries again.
- Where both sides are possible, the one that deletes less:
  - photo deleted, but the list file could not be written: the clip stays until the next Execute;
  - app stopped between photo and clip: the clip stays on the disk with its mark. The next
    Execute takes it. When it is the only file left of its group, the list does not show it and
    Execute leaves it, as with every file that is alone in its group.
- A photo that was gone from the disk already keeps no clip, or no Execute would ever take it.
- Measured on a made-up list of 100,000 rows with 50,000 files to delete, without the deletes
  themselves: 0.05 s when no file is a video, 1.2 s when every second one is a clip. No file is
  read or looked up for it.
- The random users of the list now also meet files that Execute cannot delete. Their own
  Executes met a Live Photo with such a file almost never, so each of them executes once more at
  the end.
- Still open: the last clip of a copy in another folder that was skipped earlier.
