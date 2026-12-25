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
  themselves: 0.05 s when no file is a video, 1.2 s when every second one is a clip. (Measured again
  below, after the disk had to be asked about other clips.)
- The random users of the list now also meet files that Execute cannot delete. Their own
  Executes met a Live Photo with such a file almost never, so each of them executes once more at
  the end.

## One rule at each place

Four reviews in a row found one more single case. So each of the two places now has one rule that
is decided from the state alone (`R-REVIEW-7`):

- **Window, Undo** (`clipsFreedByUndo` in `frontend/src/lib/clipsThen.ts`): an Undo that lets a
  photo stay frees its marked clips as Keep on it does, by the same function. The one exception
  is a clip that was marked although its photo stayed, just before the undone press. Before,
  an Undo judged only the clips that its own press had changed: mark a copy, mark the original
  (its clip goes along), undo, Execute, and the copy had lost the last clip.
- **Execute** (`ClipsOfExecute` in `core/app_service/live_clips.py`): a clip goes along when a
  photo beside it is deleted now or was deleted before. It stays while a photo beside it could
  not be deleted, and when it is the last clip and any photo of it in the group stays: failed,
  away with its folder, skipped, or kept. This closes the case of the copy that was skipped earlier.
- **Delete** on a clip that is chosen together with its photo goes by the photo: when the photo is
  left for its lock, the clip is left too. Only a clip that is chosen without its photo is marked
  for delete by itself. **Keep** and **Skip** are always done on a chosen clip, whatever becomes of
  its photo. For a short time they left it as well, and then Execute deleted a clip that the user
  had just kept. A table test in the window and on the server goes through all marks and locks.
- The way out for a clip that stays: Keep on the clip, or on the copy it stays for.
- Known and left as it is: the last clip cannot be deleted while a copy of its photo stays, once
  its own photo is deleted. That deletes less.
- The random users now also meet files that are gone, a folder that is away, and copies that are
  locked, skipped or without a clip. This found the Set Action that marked a clip beside a photo
  that was skipped before, an Undo of a group decision that opened a lock which was there before, and
  two Undos of a Skip that left a clip marked: one whose mark the window had not shown, and one that
  was alone in its group, so that no list showed it.
- The random users still find one older fault, with photos as well as clips: the user's own mark
  whose answer got lost can come up at a later read without a message.
- Time of a press in the window, in a list of 100,000 rows of which three in four belong to Live
  Photos (one computer, median): Skip of 6,250 files 90 -> 46 ms, Undo of a Set Action on the whole
  list 298 -> 212 ms (165 in an earlier run), Set Action on the whole list 228 -> 166 ms. Server: Skip of 1,000 photos with
  their clips 0.84 -> 0.38 s, because all paths are checked at once instead of one by one.
- Execute of 50,000 files in 100,000 rows, the rule alone: 0.07 s without videos, at most 3.4 s when
  every second file is a last clip whose copy stays. Only for such a clip the disk is asked.
