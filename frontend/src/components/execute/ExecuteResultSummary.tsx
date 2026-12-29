// ExecuteResultSummary — renders the Files-Not-Found / Files-Failed-to-Delete /
// Files-Kept split after an Execute completes (#742, #1025). Mirrors the desktop's two
// QMessageBox.warning dialogs (app/views/dialogs/execute_action_dialog.py
// _on_execute, execute_dialog.files_not_found_* / files_failed_*) as inline
// sections instead of blocking dialogs — the web keeps the execute dialog
// open and lets the user review both lists alongside the (now-updated) tree.
//
// Renders nothing when all lists are empty (the common all-succeeded case).
// This is purely additive to the existing generic `executeError` alert,
// which still covers whole-operation errors (e.g. a locked-paths 409).

import { useT } from "@/i18n/useT";
import {
  EXECUTE_RESULT_MISSING,
  EXECUTE_RESULT_FAILED,
  EXECUTE_RESULT_GONE,
  EXECUTE_RESULT_KEPT,
} from "@/testids";

export interface ExecuteResultSummaryProps {
  /** Paths that no longer existed on disk when Execute ran. */
  missing: string[];
  /**
   * Each element is a [path, reason] pair. `reason` is the decoded winerror
   * reason (infrastructure/winerror_reasons.py) when the OS error carried a
   * known code, else the raw exception message; or one of the
   * codes that `reasonText` knows. Those of `KEPT` are shown apart.
   */
  failed: [string, string][];
  /** Files that are gone, but still marked in the list: that could not be written. */
  unwritten?: string[];
  /** Files that are gone, although their delete reported an error. */
  goneWithError?: string[];
  /** An error ended the deletes early. */
  isStopped?: boolean;
}

/** The reasons of files that no delete has failed for: they stay on purpose, or were
 * never to be deleted. Every other file of `failed` is a failed delete. */
const KEPT: ReadonlySet<string> = new Set([
  "locked_meanwhile",
  "handled_meanwhile",
  "unmarked_meanwhile",
  "clip_photo_not_deleted",
  "skip_not_saved",
  "skip_locked",
]);

/** The words for the reasons of the app itself (core/app_service/live_clips.py,
 * execute_service.py); those of Windows as they are. */
function reasonText(reason: string, t: ReturnType<typeof useT>): string {
  switch (reason) {
    case "locked_meanwhile":
      return t(
        "web.execute_dialog.reason.locked_meanwhile",
        "It was locked while Execute was running, so it was kept."
      );
    case "handled_meanwhile":
      return t(
        "web.execute_dialog.reason.handled_meanwhile",
        "It was taken out of the list while Execute was running, so it was kept."
      );
    case "unmarked_meanwhile":
      return t(
        "web.execute_dialog.reason.unmarked_meanwhile",
        "It was no longer marked for delete when its turn came, so it was kept."
      );
    case "clip_photo_not_deleted":
      return t(
        "web.execute_dialog.reason.clip_photo_not_deleted",
        "A photo of this Live Photo stays, so its clip was kept too."
      );
    case "not_recorded":
      return t(
        "web.execute_dialog.reason.not_recorded",
        "The app could not write down what it would delete, so it left the file alone."
      );
    case "outside_allowed_roots":
      return t(
        "web.execute_dialog.reason.outside_allowed_roots",
        "It is not in the folders of this list, so the app did not touch it."
      );
    case "skip_not_saved":
      return t(
        "web.execute_dialog.reason.skip_not_saved",
        "It was to be skipped, but that could not be saved. The file is untouched and still in the list: press Execute again."
      );
    case "skip_locked":
      return t(
        "web.execute_dialog.reason.skip_locked",
        "It was to be skipped, but it was locked while Execute was running, so it stays in the list."
      );
    case "stopped_in_doubt":
      return t(
        "web.execute_dialog.reason.stopped_in_doubt",
        "Something went wrong at this file, so the app stopped here and deleted nothing more. Press Execute again for the files that are still marked."
      );
    default:
      return reason;
  }
}

export function ExecuteResultSummary({
  missing,
  failed,
  unwritten = [],
  goneWithError = [],
  isStopped = false,
}: ExecuteResultSummaryProps) {
  const t = useT();
  const gone = [...new Set([...unwritten, ...goneWithError])];
  if (missing.length === 0 && failed.length === 0 && gone.length === 0) return null;
  const kept = failed.filter(([, reason]) => KEPT.has(reason));
  const notDeleted = failed.filter(([, reason]) => !KEPT.has(reason));

  return (
    <div className="mt-2 flex flex-col gap-2 text-sm">
      {gone.length > 0 && (
        <div
          data-testid={EXECUTE_RESULT_GONE}
          className="rounded-[8px] border border-caution-line border-l-[3px] bg-caution-bg px-[12px] py-[10px] text-caution-ink"
        >
          <p className="text-[13px] font-medium leading-[1.5]">
            <span aria-hidden="true" className="mr-2 text-[12px]">
              ▲
            </span>
            {t("web.execute_dialog.files_gone_title", "Deleted, With a Problem")}
          </p>
          <ul className="mt-1 list-disc pl-5 text-[13px] leading-[1.5]">
            {gone.map((path) => (
              <li key={path} className="[overflow-wrap:anywhere]">
                {path} —
                {goneWithError.includes(path) &&
                  ` ${t(
                    "web.execute_dialog.gone_with_error",
                    "It is gone, although an error was reported. It may not be in the Recycle Bin."
                  )}`}
                {unwritten.includes(path) &&
                  ` ${t(
                    "web.execute_dialog.gone_not_written",
                    "It is gone, but the list could not be updated, so it is still marked there. The next Execute will only say that it was not found."
                  )}`}
              </li>
            ))}
          </ul>
          {isStopped && !failed.some(([, reason]) => reason === "stopped_in_doubt") && (
            <p className="mt-1 text-[13px] leading-[1.5]">
              {t(
                "web.execute_dialog.gone_stopped",
                "The app stopped there and deleted nothing more. Press Execute again for the files that are still marked."
              )}
            </p>
          )}
        </div>
      )}
      {missing.length > 0 && (
        <div
          data-testid={EXECUTE_RESULT_MISSING}
          className="rounded-[8px] border border-caution-line border-l-[3px] bg-caution-bg px-[12px] py-[10px] text-caution-ink"
        >
          {/* Not found is the caution half of the post-execute split (the
              failed half below keeps the danger role): the files are gone,
              which is the outcome the user asked for, reported rather than
              warned about. Same three tokens as the two banners above. */}
          <p className="text-[13px] font-medium leading-[1.5]">
            <span aria-hidden="true" className="mr-2 text-[12px]">
              ▲
            </span>
            {t("web.execute_dialog.files_not_found_title", "Files Not Found")}
          </p>
          <ul className="mt-1 list-disc pl-5 text-[13px] leading-[1.5]">
            {missing.map((path) => (
              <li key={path} className="[overflow-wrap:anywhere]">
                {path}
              </li>
            ))}
          </ul>
        </div>
      )}
      {notDeleted.length > 0 && (
        <div
          data-testid={EXECUTE_RESULT_FAILED}
          className="rounded border border-danger-warm/40 bg-delete-row p-2"
        >
          <p className="font-medium text-danger-warm">
            {t(
              "web.execute_dialog.files_failed_title",
              "Files Failed to Delete"
            )}
          </p>
          <ul className="mt-1 list-disc pl-5 text-danger-warm">
            {notDeleted.map(([path, reason]) => (
              <li key={path} className="[overflow-wrap:anywhere]">
                {path} — {reasonText(reason, t)}
              </li>
            ))}
          </ul>
        </div>
      )}
      {kept.length > 0 && (
        <div
          data-testid={EXECUTE_RESULT_KEPT}
          className="rounded-[8px] border border-hairline bg-panel px-[12px] py-[10px] text-ink"
        >
          <p className="text-[13px] font-medium leading-[1.5]">
            {t("web.execute_dialog.files_kept_title", "Files Kept")}
          </p>
          <ul className="mt-1 list-disc pl-5 text-[13px] leading-[1.5]">
            {kept.map(([path, reason]) => (
              <li key={path} className="[overflow-wrap:anywhere]">
                {path} — {reasonText(reason, t)}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
