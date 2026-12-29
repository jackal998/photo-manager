// The single-slot undo toast (#878 layout slice G, open questions Q5).
//
// Q5 refused a confirm dialog in front of "Keep best · delete rest" — «the
// button does not delete anything … A confirm dialog in front of a reversible,
// non-destructive action is the classic way to teach people to dismiss dialogs
// without reading — which then costs you at Execute, where the dialog matters.
// Give it an undo toast instead ("Group 12 · 4 files marked for deletion ·
// Undo", ~6 s)». So this component is the entire safety net for a bulk write,
// and three of its details are load-bearing rather than polish:
//
//   * **`role="status"`**, not `alert`: the write is not an error, and `alert`
//     interrupts a screen-reader user mid-sentence for something benign.
//   * **The timer pauses on hover / focus.** Six seconds is enough to read a
//     sentence, not enough to read it, decide, and aim — and the one user who
//     is still moving the mouse toward Undo is precisely the one who wants it.
//   * **Undo is a real `<button>`**, reachable by keyboard, because the people
//     most likely to trigger a bulk verb by accident are the ones driving the
//     list from the keyboard.
//
// The way of grouping can be changed while this is up. That is said in a second line with its
// own Undo, and the first line keeps the Undo of the action.
//
// There is no toast QUEUE: a second keep-best replaces this one (see
// `KeepBestToast` in store/types.ts for why).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { regroupedText } from "@/components/grouping/groupingText";
import { useT } from "@/i18n/useT";
import { LIST_ENGLISH } from "@/lib/decide/english";
import { deleteTotals } from "@/lib/deleteTotals";
import { isKnownWay } from "@/lib/regroup";
import { isGroupToast } from "@/store/decidedGroup";
import { useAppStore } from "@/store/useAppStore";
import { DECISION_VOCAB } from "@/components/result/DecisionControl";
import type { UndoToast } from "@/store/types";
import { MAIN_TOAST, MAIN_TOAST_GROUPING_UNDO, MAIN_TOAST_UNDO } from "@/testids";

/** Q5: «~6 s». */
export const TOAST_TIMEOUT_MS = 6000;

export function Toast() {
  const t = useT();
  const toast = useAppStore((s) => s.toast);
  const dismissToast = useAppStore((s) => s.dismissToast);
  const undoBulk = useAppStore((s) => s.undoBulk);
  const undoGroupDecision = useAppStore((s) => s.undoGroupDecision);
  const undoSkipNow = useAppStore((s) => s.undoSkipNow);
  const changeGrouping = useAppStore((s) => s.changeGrouping);
  const grouping = useAppStore((s) => s.manifest.grouping);

  // Counted from the list and not kept: a marked file that is in no group comes with the read
  // after the Undo.
  const regrouping = toast?.regrouped ?? toast;
  const groupsAfterUndo = useAppStore((s) =>
    regrouping?.isBeforeUndo === true ? s.manifest.groups : null
  );
  const totals = useMemo(
    () => (groupsAfterUndo === null ? null : deleteTotals(groupsAfterUndo)),
    [groupsAfterUndo]
  );

  const [paused, setPaused] = useState(false);
  // Milliseconds still owed when the timer was last paused. Tracked rather
  // than restarting the full 6 s on mouse-out: a user who hovered for four
  // seconds reading the sentence should get the remaining two, not a fresh
  // six that makes the toast outstay every other one.
  const remainingRef = useRef(TOAST_TIMEOUT_MS);
  const startedAtRef = useRef(0);

  // The change of the way of grouping is news too, also when it stands below the action.
  const toastId = toast === null ? null : `${toast.id}/${toast.regrouped?.id ?? ""}`;
  // A7 (#999): a lock refused on Undo opens LockConfirmDialog over this toast.
  // The timer waits for that answer, and Cancel gives the toast a full budget.
  const undoDialogOpen = useAppStore(
    (s) => s.execute.lockConflict?.op === "undo"
  );
  // So does what nobody knows yet: a mark must not come up after its Undo has gone.
  const isUnsure = toast?.isUnsure === true;
  const timerHeld = paused || undoDialogOpen || isUnsure;

  // A new toast id resets the budget — that is what makes "newest replaces
  // previous" restart the clock instead of inheriting its predecessor's tail.
  useEffect(() => {
    remainingRef.current = TOAST_TIMEOUT_MS;
    setPaused(false);
  }, [toastId]);

  // Declared before the timer effect so the reset lands first when the dialog
  // closes in the same commit that resumes the timer.
  useEffect(() => {
    if (!undoDialogOpen && !isUnsure) remainingRef.current = TOAST_TIMEOUT_MS;
  }, [undoDialogOpen, isUnsure]);

  useEffect(() => {
    if (toastId === null || timerHeld) return;
    startedAtRef.current = Date.now();
    const handle = window.setTimeout(() => {
      dismissToast();
    }, remainingRef.current);
    return () => {
      window.clearTimeout(handle);
      remainingRef.current = Math.max(
        0,
        remainingRef.current - (Date.now() - startedAtRef.current)
      );
    };
  }, [toastId, timerHeld, dismissToast]);

  const pause = useCallback(() => setPaused(true), []);
  const resume = useCallback(() => setPaused(false), []);

  if (toast === null) return null;

  const fileWord =
    toast.affectedCount === 1
      ? t("web.toast.file_singular", "file")
      : t("web.toast.file_plural", "files");
  // Three sentences, one slot. Keep-best names its group and always writes
  // `delete`; a toolbar verb (slice TB) acts on a selection that may span
  // groups and writes whichever of the three decisions was pressed, so its
  // sentence names the VERB instead — the same three words the row control
  // and the right-click menu use, from the one decision vocabulary. An
  // immediate Skip (#909) writes no decision at all: the rows LEAVE the
  // review, and the sentence says so with the count the issue requires.
  let message: string;
  const isRegrouped = toast.kind === "regrouped" || toast.kind === "regrouped-back";
  if (isRegrouped && isKnownWay(grouping)) {
    message = regroupedText(toast, grouping, t, totals);
  } else if (isGroupToast(toast) && toast.groupNumber === null) {
    // No group has exactly these files in the way of grouping in use.
    const params = { d: toast.affectedCount, m: toast.totalCount ?? 0 };
    message =
      toast.keptCount === toast.totalCount
        ? t("web.toast.last_decision_kept", LIST_ENGLISH["web.toast.last_decision_kept"], params)
        : t("web.toast.last_decision", LIST_ENGLISH["web.toast.last_decision"], params);
  } else if (toast.kind === "undone") {
    message =
      toast.affectedCount > 0
        ? t("web.toast.undone", "Undone for {count} {fileWord}", {
            count: toast.affectedCount,
            fileWord,
          })
        : toast.groupNumber !== null
          ? t("web.toast.undone_group", "Undone: group {g} is open again", {
              g: toast.groupNumber,
            })
          : toast.isReopened
            ? t("web.toast.undone_last", "Undone: your last decision is taken back")
            : t("web.toast.undone_none", LIST_ENGLISH["web.toast.undone_none"]);
  } else if (toast.kind === "skip-now") {
    message = t(
      "web.toast.skip_now",
      "{count} {fileWord} dropped from this review",
      { count: toast.affectedCount, fileWord }
    );
  } else if (toast.kind === "bulk-lock") {
    message = t("web.toast.bulk_lock", "{count} {fileWord} locked", {
      count: toast.affectedCount,
      fileWord,
    });
  } else if (toast.kind === "bulk-unlock") {
    message = t("web.toast.bulk_unlock", "{count} {fileWord} unlocked", {
      count: toast.affectedCount,
      fileWord,
    });
  } else if (toast.kind === "bulk-decision") {
    message = t("web.toast.bulk_decision", "{count} {fileWord} set to {verb}", {
      count: toast.affectedCount,
      fileWord,
      verb: t(
        DECISION_VOCAB[toast.decision ?? ""].key,
        DECISION_VOCAB[toast.decision ?? ""].fallback
      ),
    });
  } else if (toast.kind === "group-done") {
    const kept = toast.keptCount ?? 0;
    const params = {
      g: toast.groupNumber ?? 0,
      k: kept,
      m: toast.totalCount ?? 0,
      d: toast.affectedCount,
      fileWord:
        kept === 1
          ? t("web.toast.file_singular", "file")
          : t("web.toast.file_plural", "files"),
    };
    const unmarked = toast.unmarkedCount ?? 0;
    const allKept =
      unmarked === 0
        ? t("web.toast.group_all_kept", "Group {g}: all {m} {fileWord} kept, none marked.", params)
        : unmarked === 1
          ? t(
              "web.toast.group_unmarked_singular",
              "Group {g}: all {m} {fileWord} kept, 1 mark taken back.",
              params
            )
          : t(
              "web.toast.group_unmarked_plural",
              "Group {g}: all {m} {fileWord} kept, {u} marks taken back.",
              { ...params, u: unmarked }
            );
    message =
      kept === toast.totalCount
        ? allKept
        : kept === 0
          ? t(
              "web.toast.group_none_kept",
              "Group {g}: no file kept, {d} marked for delete.",
              params
            )
          : t(
              "web.toast.group_decided",
              "Group {g}: {k} {fileWord} kept, {d} marked for delete.",
              params
            );
  } else {
    message = t(
      "web.toast.keep_best",
      "Group {n} · {count} {fileWord} marked for deletion",
      { n: toast.groupNumber ?? 0, count: toast.affectedCount, fileWord }
    );
  }
  // A skip finalized `outcome`, so it is undone by /api/restore; a group
  // decision also takes back "handled"; the bulk verbs wrote decisions or locks.
  const goBack = ({ kind, wayBefore }: UndoToast) =>
    kind === "regrouped" && wayBefore !== undefined
      ? () => changeGrouping(wayBefore, true)
      : null;
  const undo =
    goBack(toast) ??
    (toast.kind === "skip-now"
      ? undoSkipNow
      : isGroupToast(toast)
        ? undoGroupDecision
        : undoBulk);
  const leftCount = toast.leftCount ?? 0;
  const changedNote =
    leftCount === 1
      ? t("web.toast.changed_since_singular", "1 file touched since stays as it is")
      : t("web.toast.changed_since_plural", "{count} files touched since stay as they are", {
          count: leftCount,
        });
  const lockedNote =
    toast.lockedCount > 0
      ? t(
          toast.lockedCount === 1
            ? "web.toast.locked_unchanged_singular"
            : "web.toast.locked_unchanged_plural",
          toast.lockedCount === 1
            ? "{count} locked file unchanged"
            : "{count} locked files unchanged",
          { count: toast.lockedCount }
        )
      : null;
  // The clips of skipped photos are still in the list, so they are not in the sentence.
  const freedCount = toast.freedCount ?? 0;
  const freedNote =
    freedCount === 1
      ? t("web.toast.clips_freed_singular", "1 clip no longer marked for delete")
      : t("web.toast.clips_freed_plural", "{count} clips no longer marked for delete", {
          count: freedCount,
        });
  const note = leftCount > 0 ? changedNote : freedCount > 0 ? freedNote : lockedNote;
  const { regrouped } = toast;
  const undoGrouping = t("web.toast.undo_grouping", "Undo the change of grouping");

  return (
    // Bottom-centre, ABOVE the 30px status strip rather than over it — the
    // status bar is where the delete counter and the two error lines live, and
    // a toast that covers them hides exactly the numbers this action changed.
    // The wrapper spans the full viewport width so the box can centre in it,
    // which would make it a full-width invisible click shield over the tree.
    // `pointer-events-none` here and `pointer-events-auto` on the BOX is what
    // keeps the shield from existing — a pair that must move together, and
    // whose breakage is silent (nothing throws; clicks just stop landing).
    // s75 hit-tests both halves.
    // z-[60]: above a dialog's z-50 scrim. Set Action opened from the Execute
    // dialog raises this toast while that dialog is still open (#1009, s30).
    <div className="pointer-events-none fixed inset-x-0 bottom-12 z-[60] flex justify-center px-4">
      <div
        data-testid={MAIN_TOAST}
        role="status"
        onMouseEnter={pause}
        onMouseLeave={resume}
        onFocus={pause}
        onBlur={resume}
        className={[
          "pointer-events-auto flex max-w-[min(90vw,42rem)] flex-col gap-1",
          "rounded-[10px] border border-hairline-input bg-panel px-4 py-2",
          "text-[12.5px] text-ink shadow-lg",
        ].join(" ")}
      >
        <ToastLine
          message={message}
          note={note}
          onUndo={toast.kind === "undone" || toast.kind === "regrouped-back" ? null : undo}
          undoTestid={MAIN_TOAST_UNDO}
          undoName={isRegrouped ? undoGrouping : t("web.toast.undo_action", "Undo the last action")}
          isUndoing={toast.undoing}
        />
        {regrouped !== undefined && isKnownWay(grouping) && (
          <ToastLine
            message={regroupedText(regrouped, grouping, t, totals)}
            note={null}
            onUndo={goBack(regrouped)}
            undoTestid={MAIN_TOAST_GROUPING_UNDO}
            undoName={undoGrouping}
            isUndoing={regrouped.undoing}
          />
        )}
      </div>
    </div>
  );
}

interface ToastLineProps {
  message: string;
  note: string | null;
  /** Null: there is nothing to take back. */
  onUndo: (() => unknown) | null;
  undoTestid: string;
  /** Two buttons say "Undo": what this one takes back. */
  undoName: string;
  isUndoing: boolean;
}

/** One sentence, and the Undo of what it says. */
function ToastLine({ message, note, onUndo, undoTestid, undoName, isUndoing }: ToastLineProps) {
  const t = useT();
  return (
    <div className="flex items-center gap-2">
      <span className="min-w-0 break-words">{message}</span>
      {note !== null && (
        <>
          <span className="text-ink-hairline">·</span>
          <span className="min-w-0 break-words text-ink-muted">{note}</span>
        </>
      )}
      {onUndo !== null && (
        <>
          <span className="text-ink-hairline">·</span>
          <button
            type="button"
            data-testid={undoTestid}
            aria-label={undoName}
            disabled={isUndoing}
            onClick={() => void onUndo()}
            className={[
              "flex-shrink-0 rounded-[6px] px-2 py-0.5 font-semibold text-warm",
              "hover:bg-panel-hover disabled:opacity-50",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-warm",
            ].join(" ")}
          >
            {t("web.toast.undo", "Undo")}
          </button>
        </>
      )}
    </div>
  );
}
