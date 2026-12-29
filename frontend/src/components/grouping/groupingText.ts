// The two ways of grouping in words. No text may say that a group of the stricter way holds
// copies of one photo only: photos of different moments can look nearly the same.
import type { useT } from "@/i18n/useT";
import type { GroupingWay } from "@/lib/regroup";
import type { DeleteTotals } from "@/lib/deleteTotals";
import type { UndoToast } from "@/store/types";

type Translate = ReturnType<typeof useT>;

interface WayText {
  name: string;
  /** The name inside a sentence. */
  inText: string;
  help: string;
}

export function wayText(way: GroupingWay, t: Translate): WayText {
  if (way === "look_alikes") {
    return {
      name: t("web.grouping.look_alikes", "Look-alikes"),
      inText: t("web.grouping.look_alikes_in_text", "look-alikes"),
      help: t(
        "web.grouping.look_alikes_help",
        "Photos that look the same or nearly the same: copies, but also photos taken at different moments."
      ),
    };
  }
  return {
    name: t("web.grouping.look_alikes_and_bursts", "Look-alikes and bursts"),
    inText: t("web.grouping.look_alikes_and_bursts_in_text", "look-alikes and bursts"),
    help: t(
      "web.grouping.look_alikes_and_bursts_help",
      "Also photos that look different but were taken together: in a burst, or after the camera moved a little."
    ),
  };
}

/** The change to `way` when an Undo came after it. @param now the marks of the list now */
function regroupedBeforeUndo(now: DeleteTotals, way: GroupingWay, t: Translate): string {
  const params = { w: wayText(way, t).inText, n: now.count, m: now.notInList };
  if (now.count === 0) {
    return t(
      "web.toast.regrouped_undone",
      "Now grouping {w}. No file is marked for delete.",
      params
    );
  }
  if (now.notInList === 0) {
    return now.count === 1
      ? t("web.toast.regrouped_undone_singular", "Now grouping {w}. 1 file to delete.", params)
      : t("web.toast.regrouped_undone_plural", "Now grouping {w}. {n} files to delete.", params);
  }
  return now.count === 1
    ? t(
        "web.toast.regrouped_undone_not_in_list_singular",
        "Now grouping {w}. 1 file to delete, {m} not in this list.",
        params
      )
    : t(
        "web.toast.regrouped_undone_not_in_list_plural",
        "Now grouping {w}. {n} files to delete, {m} not in this list.",
        params
      );
}

/** The message after a change to `way`: it says that no mark has changed.
 *  @param now the marks of the list now; null: no Undo came after the change */
export function regroupedText(
  toast: UndoToast,
  way: GroupingWay,
  t: Translate,
  now: DeleteTotals | null
): string {
  if (now !== null) return regroupedBeforeUndo(now, way, t);
  const params = {
    w: wayText(way, t).inText,
    n: toast.affectedCount,
    m: toast.notInListCount ?? 0,
  };
  if (toast.kind === "regrouped-back") {
    return t("web.toast.regrouped_back", "Grouping {w} again. No mark changed.", params);
  }
  if (params.n === 0) {
    return t("web.toast.regrouped", "Now grouping {w}. No mark changed.", params);
  }
  if (params.m === 0) {
    return params.n === 1
      ? t(
          "web.toast.regrouped_marked_singular",
          "Now grouping {w}. No mark changed: still 1 file to delete.",
          params
        )
      : t(
          "web.toast.regrouped_marked_plural",
          "Now grouping {w}. No mark changed: still {n} files to delete.",
          params
        );
  }
  return params.n === 1
    ? t(
        "web.toast.regrouped_not_in_list_singular",
        "Now grouping {w}. No mark changed: still 1 file to delete, {m} not in this list.",
        params
      )
    : t(
        "web.toast.regrouped_not_in_list_plural",
        "Now grouping {w}. No mark changed: still {n} files to delete, {m} not in this list.",
        params
      );
}
