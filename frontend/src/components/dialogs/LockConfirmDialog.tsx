// LockConfirmDialog — shown when POST /api/execute, POST /api/remove,
// or PATCH /api/decision (#733) returns a 409 locked_paths conflict, and before a
// group decision that would change a locked row.
//
// Driven entirely by store.execute.lockConflict:
//   - null  → dialog hidden (not mounted)
//   - set   → dialog open; op tells us whether the original call was
//             "execute", "remove", "prune", "decision", or "decide-group".
//
// Three outcomes:
//   Unlock & Apply  → re-run the original op naming the rows this dialog
//                     showed (confirmedLocked, A6/A8; never a boolean force)
//   Unlocked Only   → re-run the original op with the locked paths excluded
//   Cancel          → clear lockConflict, do nothing
//   op "undo" (A7, #999): Unlock & Apply → the Undo again with {confirmedLocked},
//                     Unlocked only → with {excludePaths}; Cancel leaves the
//                     toast up. Wording as "decision".
//
// Body copy is context-sensitive:
//   op === "execute"  → "About to DELETE N locked files (Recycle Bin)"
//                       (IMMEDIATE danger — deletion is via send2trash, not
//                       permanent; #wording-audit corrected the earlier
//                       "permanently DELETED" claim to match
//                       DeleteConfirmDialog's accurate recycle-bin wording).
//                       Skip-only rows get a "skipped, left on disk" copy and
//                       a mixed set names both fates (#972).
//   op === "remove"   → "N locked files will be skipped or force-unlocked"
//                       (DEFERRED — remove doesn't delete)
//   op === "prune"    → "N locked singleton groups would be pruned" (#686 D6
//                       gate; verdicts route to resolvePruneLock, NOT a
//                       re-run of an op)
//   op === "decision" → "N locked rows would be affected" (DEFERRED — Qt
//                       #417 parity: setting a decision doesn't delete
//                       anything, it only queues it for a later Execute).
//                       Unlock & Apply is NOT destructive for this op.
//   op === "decide-group" → "N locked rows would change" (DEFERRED, same
//                       reasoning as "decision" — it only sets marks). Re-runs
//                       decideGroup with the same wanted state.
//   op === "restore"  → "N locked rows go back into review and are unlocked"
//                       (#981; the Undo of an immediate Skip hit a locked row).
//                       Nothing is deleted, so Unlock & Apply is NOT destructive.

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import type { Group } from "@/api/types";
import { withLockedLeft } from "@/lib/clipsInList";
import { findGroup, withoutLocked } from "@/lib/groupState";
import { useAppStore } from "@/store/useAppStore";
import type { DecideGroupArgs, LockConflict, UndoOpts } from "@/store/types";
import { useDecideMany } from "@/store/decideMany";
import { useDecideView, type LockAnswer } from "@/store/decideView";
import { answeredExecute, answeredMarks, stillStands } from "@/store/presses";
import { useT } from "@/i18n/useT";
import {
  LOCK_CONFIRM_BTN_CANCEL,
  LOCK_CONFIRM_BTN_UNLOCK_APPLY,
  LOCK_CONFIRM_BTN_UNLOCKED_ONLY,
  LOCK_CONFIRM_DIALOG,
} from "@/testids";

/**
 * Splits locked rows by what Execute would do to them (#972). A locked path
 * the dialog cannot find in the groups counts as Delete: that copy is the
 * stronger warning, so an unknown row is never understated as a Skip.
 */
function countExecuteFates(
  groups: Group[],
  lockedPaths: string[]
): { deleteN: number; skipN: number } {
  const decisionByPath = new Map<string, string>();
  for (const group of groups) {
    for (const item of group.items) {
      decisionByPath.set(item.file_path, item.user_decision);
    }
  }
  let deleteN = 0;
  let skipN = 0;
  for (const p of lockedPaths) {
    if (decisionByPath.get(p) === "ignore") {
      skipN += 1;
    } else {
      deleteN += 1;
    }
  }
  return { deleteN, skipN };
}

/** The group decision the question is about, ready to be sent again. */
function pressedGroup(conflict: LockConflict | null): DecideGroupArgs | null {
  if (conflict?.groupNumber === undefined || conflict.decide === undefined) return null;
  const { groupNumber, manifestPath, decide, originalPaths } = conflict;
  return {
    ...decide,
    groupNumber,
    pressed: { manifestPath, filePaths: originalPaths ?? [] },
  };
}

export function LockConfirmDialog() {
  const lockConflict = useAppStore((s) => s.execute.lockConflict);
  const groups = useAppStore((s) => s.manifest.groups);
  const executeDecisions = useAppStore((s) => s.executeDecisions);
  const removeFromList = useAppStore((s) => s.removeFromList);
  const setDecisions = useAppStore((s) => s.setDecisions);
  const resolvePruneLock = useAppStore((s) => s.resolvePruneLock);
  const decideGroup = useAppStore((s) => s.decideGroup);
  const restoreToReview = useAppStore((s) => s.restoreToReview);
  const undoBulk = useAppStore((s) => s.undoBulk);
  const undoGroupDecision = useAppStore((s) => s.undoGroupDecision);
  // The view tells what became of its Undo, and brings the choice back.
  const undoGroup = (opts: UndoOpts) => {
    const source = useAppStore.getState().groupDecision?.source;
    if (source === "page") return useDecideMany.getState().undo(opts);
    return source === "view" || useDecideView.getState().session.isOpen
      ? useDecideView.getState().undo(opts)
      : undoGroupDecision(opts);
  };
  const undo = lockConflict?.undoesGroup ? undoGroup : undoBulk;
  const set = useAppStore.setState;
  const t = useT();

  const isOpen = lockConflict !== null;
  const lockedPaths = lockConflict?.paths ?? [];
  // A7: Undo's dialog reuses the decision wording. Its buttons route on rawOp.
  const rawOp = lockConflict?.op ?? "execute";
  const op = rawOp === "undo" ? "decision" : rawOp;
  const n = lockedPaths.length;
  const originalPathsLen = lockConflict?.originalPaths?.length ?? 0;

  function clearConflict() {
    set((s) => ({
      ...s,
      execute: { ...s.execute, lockConflict: null },
    }));
  }

  /** The files, the list or the Undo it is about are not there any more: write nothing. */
  function isTooLate(): boolean {
    if (lockConflict === null || stillStands(lockConflict, useAppStore.getState())) return false;
    set((s) => ({
      ...s,
      manifest: { ...s.manifest, error: lockConflict.notSaved ?? null },
      execute: { ...s.execute, lockConflict: null },
    }));
    return true;
  }

  // "Decide one by one" asked: it knows what the pictures showed, and it has to
  // go on to the next group after the answer.
  const isFromView = lockConflict?.decide?.source === "view";
  const answerView = (answer: LockAnswer) =>
    useDecideView.getState().answerLocks(answer, lockedPaths);

  function handleUnlockApply() {
    if (isFromView) return answerView("unlock");
    if (isTooLate()) return;
    // Prune-context gate (#686): resolvePruneLock reads lockConflict.paths then
    // clears it — must NOT pre-clear here, or it would see an empty locked set.
    if (op === "prune") {
      void resolvePruneLock("unlock-apply");
      return;
    }
    if (rawOp === "undo") {
      // A7: the store already lists earlier rounds' confirmed rows in paths
      // (H1), so naming paths confirms everything the user has agreed to.
      clearConflict();
      void undo({ confirmedLocked: lockedPaths });
      return;
    }
    // Capture the ORIGINAL scope before clearConflict() nulls the store field.
    // "Unlock & Apply" must re-run the SAME scope the user originally acted on
    // (force-unlocking the locked rows), NOT broaden or narrow it:
    //   - execute: re-running unscoped would execute the WHOLE manifest, deleting
    //     files outside a "Execute selected" scope (over-deletion).
    //   - remove: re-running with only lockedPaths would drop the unlocked files
    //     the user asked to remove (silent under-action).
    //   - decision: re-running with only lockedPaths would leave the unlocked
    //     rows' decision unset (silent under-action), same reasoning as remove.
    const marks = lockConflict && answeredMarks(lockConflict, true);
    const pressed = pressedGroup(lockConflict);
    const execution = lockConflict && answeredExecute(lockConflict, true, groups);
    const undoable = lockConflict?.undoable;
    const { relock, freed, undoId } = lockConflict ?? {};
    clearConflict();
    if (op === "execute") {
      // A8: name the rows this dialog showed. A row locked after it opened is
      // not named, so the server answers a second 409 for it alone.
      if (execution !== null) void executeDecisions(execution);
    } else if (op === "decision") {
      // A6: name the rows this dialog showed. A row locked after it opened is
      // not in lockedPaths, so the server answers a second 409 for it alone.
      if (marks !== null) void setDecisions(marks.paths, marks.decision, marks.opts);
    } else if (op === "decide-group") {
      if (pressed !== null) {
        void decideGroup({ ...pressed, confirmedLocked: lockedPaths });
      }
    } else if (op === "restore") {
      const opts = { confirmedLocked: lockedPaths, relock, freed, undoId };
      void restoreToReview(marks?.paths ?? [], opts);
    } else {
      // #1007 — a forced Skip offers Undo like any other Skip.
      void removeFromList(marks?.paths ?? [], lockedPaths, { undoable });
    }
  }

  function handleUnlockedOnly() {
    if (isFromView) return answerView("unlocked-only");
    if (isTooLate()) return;
    if (op === "prune") {
      // Hold the locked singletons; continue pruning the unlocked buckets.
      void resolvePruneLock("unlocked-only");
      return;
    }
    if (rawOp === "undo") {
      // A7: every locked row in paths is left out, as "Unlocked only" means
      // everywhere else; the rest of the Undo proceeds.
      clearConflict();
      void undo({ excludePaths: lockedPaths });
      return;
    }
    // Capture before clearConflict() nulls the store field.
    const original = lockConflict?.originalPaths ?? [];
    const marks = lockConflict && answeredMarks(lockConflict, false);
    const pressed = pressedGroup(lockConflict);
    const execution = lockConflict && answeredExecute(lockConflict, false, groups);
    const undoable = lockConflict?.undoable;
    const { relock, freed, undoId } = lockConflict ?? {};
    clearConflict();
    if (op === "execute") {
      // Re-run execute with only the unlocked subset in scope.
      if (execution !== null) void executeDecisions(execution);
    } else if (op === "decision") {
      // Re-run setDecisions with only the unlocked subset; nothing to do if
      // every original path was locked.
      if (marks !== null && marks.paths.length > 0) {
        void setDecisions(marks.paths, marks.decision, marks.opts);
      }
    } else if (op === "decide-group") {
      // The same decision with the locked rows left as they are now. Of Keep best, the
      // clip of a photo that stays for its lock stays too.
      if (pressed !== null) {
        const items =
          findGroup(groups, pressed.groupNumber, original)?.items ?? [];
        const withoutThem = pressed.source === "keep-best" ? withLockedLeft : withoutLocked;
        void decideGroup({
          ...pressed,
          ...withoutThem(items, pressed, lockedPaths),
          lockedLeft: lockedPaths.length,
        });
      }
    } else if (op === "restore") {
      // Restore only the unlocked subset; the locked rows stay dismissed.
      const opts = { relock, freed, undoId, leftForLock: lockedPaths };
      void restoreToReview(marks?.paths ?? [], opts);
    } else {
      // Re-run remove with only the unlocked subset.
      void removeFromList(marks?.paths ?? [], [], { undoable, leftForLock: lockedPaths });
    }
  }

  function handleCancel() {
    if (isFromView) return answerView("cancel");
    if (op === "prune") {
      // Cancel does NOT abort the prune (Qt parity; pre-request gate only: a
      // late 409's Cancel writes nothing) — it holds the locked singletons and
      // still offers/sweeps the unlocked buckets.
      void resolvePruneLock("cancel");
      return;
    }
    clearConflict();
  }

  // Singular/plural word forms chosen by count, translated separately rather
  // than flattened to "(s)" — zh_TW has no plural marking, so its singular
  // and plural keys carry the same Chinese word; en's keep correct grammar
  // ("1 locked file is" vs "2 locked files are"), matching the pattern
  // DeleteConfirmDialog already uses for fileWord (review finding: the
  // flattened templates below previously rendered "1 locked file(s) are").
  const fileWord =
    n === 1
      ? t("web.lock_confirm.file_singular", "file")
      : t("web.lock_confirm.file_plural", "files");
  const isWord =
    n === 1
      ? t("web.lock_confirm.is_singular", "is")
      : t("web.lock_confirm.is_plural", "are");
  const rowWord =
    n === 1
      ? t("web.lock_confirm.row_singular", "row")
      : t("web.lock_confirm.row_plural", "rows");
  const groupWord =
    n === 1
      ? t("web.lock_confirm.group_singular", "group")
      : t("web.lock_confirm.group_plural", "groups");
  const pronounWord =
    n === 1
      ? t("web.lock_confirm.pronoun_singular", "it")
      : t("web.lock_confirm.pronoun_plural", "them");

  // Execute copy depends on what Execute would do to the locked rows (#972):
  // a locked Skip row leaves the review and stays on disk; a Delete row goes
  // to the Recycle Bin. Only Delete-only keeps the original delete wording.
  const fates = op === "execute" ? countExecuteFates(groups, lockedPaths) : null;
  const executeSkipOnly = fates !== null && fates.skipN > 0 && fates.deleteN === 0;
  const executeMixed = fates !== null && fates.skipN > 0 && fates.deleteN > 0;
  const deleteWord =
    fates?.deleteN === 1
      ? t("web.lock_confirm.file_singular", "file")
      : t("web.lock_confirm.file_plural", "files");
  const skipWord =
    fates?.skipN === 1
      ? t("web.lock_confirm.file_singular", "file")
      : t("web.lock_confirm.file_plural", "files");

  // F5 (design ruling, #984): "Unlock & Apply" is destructive only when an
  // execute will send at least one locked file to the Recycle Bin. Every other
  // op and a Skip-only execute keep the default weight. The ⊗ glyph marks the
  // destructive state so it reads in grayscale too (the warm and danger-warm
  // colours have almost the same lightness).
  const isDestructive = op === "execute" && (fates?.deleteN ?? 0) >= 1;

  const title =
    op === "execute"
      ? fates?.deleteN === 0
        ? t("web.lock_confirm.title_remove", "Locked files in skip scope")
        : t("web.lock_confirm.title_execute", "Locked files in delete scope")
      : op === "remove"
        ? t("web.lock_confirm.title_remove", "Locked files in skip scope")
        : op === "decision"
          ? t("web.lock_confirm.title_decision", "Locked rows affected")
          : op === "decide-group"
            ? t("web.lock_confirm.title_decide_group", "Locked rows in this group")
            : op === "restore"
              ? t("web.lock_confirm.title_restore", "Locked rows going back into review")
              : t("web.lock_confirm.title_prune", "Locked singleton groups");
  const description =
    op === "execute"
      ? executeMixed
        ? t(
            "web.lock_confirm.body_execute_mixed",
            "{deleteN} locked {deleteWord} will be deleted (sent to the Recycle Bin), and {skipN} locked {skipWord} will be skipped (left on disk, dropped from this review). Unlock and proceed, or leave the locked files out.",
            { deleteN: fates?.deleteN ?? 0, deleteWord, skipN: fates?.skipN ?? 0, skipWord }
          )
        : executeSkipOnly
          ? t(
              "web.lock_confirm.body_execute_skip",
              "{n} locked {fileWord} {isWord} about to be skipped (left on disk, dropped from this review). Unlock and proceed, or leave the locked files out.",
              { n, fileWord, isWord }
            )
          : t(
              "web.lock_confirm.body_execute",
              "{n} locked {fileWord} {isWord} about to be deleted (sent to the Recycle Bin). Unlock and proceed, or leave the locked files out.",
              { n, fileWord, isWord }
            )
      : op === "remove"
        ? t(
            "web.lock_confirm.body_remove",
            "{n} locked {fileWord} {isWord} about to be skipped (left on disk, dropped from this review). Unlock and skip, or skip the unlocked files only.",
            { n, fileWord, isWord }
          )
        : op === "decision"
          ? t(
              "web.lock_confirm.body_decision",
              "Setting this decision would change {originalPathsLen} row(s); {n} {isWord} locked. Nothing is deleted yet — this only queues the decision. Unlock and set all, set only the unlocked rows, or cancel.",
              { originalPathsLen, n, isWord }
            )
          : op === "decide-group"
            ? t(
                "web.lock_confirm.body_decide_group",
                "Your decision about this group would change {n} locked {rowWord}. Nothing is deleted yet — this only sets the marks. Unlock and apply to all, apply to the unlocked rows only, or cancel.",
                { n, rowWord }
              )
            : op === "restore"
              ? t(
                  "web.lock_confirm.body_restore",
                  "{n} locked {fileWord} {isWord} about to go back into review and be unlocked. Nothing is deleted: restored files stay on disk. Unlock and restore, restore only the unlocked files, or cancel.",
                  { n, fileWord, isWord }
                )
            : t(
                "web.lock_confirm.body_prune",
                "{n} locked singleton {groupWord} would be pruned. Unlock and prune {pronoun}, or keep {pronoun} in the list.",
                { n, groupWord, pronoun: pronounWord }
              );

  return (
    <Dialog open={isOpen} onOpenChange={(open) => !open && handleCancel()}>
      <DialogContent data-testid={LOCK_CONFIRM_DIALOG}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {lockedPaths.length > 0 && (
          <ul className="max-h-40 overflow-y-auto text-xs text-ink-muted space-y-0.5 my-2">
            {lockedPaths.map((p) => (
              <li key={p} className="truncate font-mono">
                {p}
              </li>
            ))}
          </ul>
        )}
        <DialogFooter className="gap-2">
          <Button
            variant="outline"
            data-testid={LOCK_CONFIRM_BTN_CANCEL}
            onClick={handleCancel}
          >
            {t("web.lock_confirm.cancel", "Cancel")}
          </Button>
          <Button
            variant="outline"
            data-testid={LOCK_CONFIRM_BTN_UNLOCKED_ONLY}
            onClick={handleUnlockedOnly}
          >
            {t("web.lock_confirm.unlocked_only", "Unlocked only")}
          </Button>
          <Button
            variant={isDestructive ? "destructive" : "default"}
            data-testid={LOCK_CONFIRM_BTN_UNLOCK_APPLY}
            onClick={handleUnlockApply}
          >
            {isDestructive && (
              <span aria-hidden="true" className="mr-1">
                ⊗
              </span>
            )}
            {t("web.lock_confirm.unlock_apply", "Unlock & Apply")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
