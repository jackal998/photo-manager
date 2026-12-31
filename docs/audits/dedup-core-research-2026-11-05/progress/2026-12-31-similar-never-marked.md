# 2026-12-31 — A similar photo is never marked by the scan

The switch of rule B8 is gone, by the owner's decision of 2026-12-31. No setting, no request and
no default argument can make a scan mark a photo that is merely similar (`R-SCAN-7`). The user can
still choose to delete it.

- **Why:** on a copy of the owner's list (7,667 groups, counted by the local session) "confirm below"
  at medium with B8 off marked 1,516 similar photos. 403 of them were taken more than a minute from
  the nearest file that stays, and 467 have no date on one side. With B8 on, or at high, none.
- **An older page or settings file** may still say B8. It is accepted, it changes nothing, and the
  other rules in it count.
- **Checked:** 60,000 random groups, old code with B8 on against the new code, at both thresholds:
  the same marks, stamps, doubts and log entries. **Keep best** gives the same plan on all of them.
- **"Confirm below" still changes marks a little.** At medium, a group with a similar photo gets its
  keeper stamp, and the scan's original in it is marked when the kept file is the very same picture
  (`R-SCAN-14`), with its Live video. At high such a group waits for the user.
- **Rules version** is v7. The facts files of `scripts/scan_replay.py` name the rules, so older ones are
  refused and have to be made again.
