// Enter in the list opens "Decide one by one" at the group with the frame.
//
// On the document, because the frame counts also when nothing has the focus. A
// header that has the focus answers for itself (GroupRow), a button or a text
// field that has it keeps its Enter.

import { useCallback, useEffect, type RefObject } from "react";

import type { Look } from "@/lib/needsLook";
import { useDecideView } from "@/store/decideView";

const LAYERS = '[role="dialog"], [role="alertdialog"], [role="menu"]';

export function useOpenDecideView(
  list: RefObject<HTMLElement | null>,
  /** The group of the row with the frame; null when no row has it. */
  groupAtCursor: number | null,
  lookByGroup: ReadonlyMap<number, Look>
): (groupNumber: number) => void {
  const open = useCallback(
    (groupNumber: number) => {
      // A group the app is sure about has nothing to decide.
      const look = lookByGroup.get(groupNumber) ?? "none";
      if (look === "none") return;
      useDecideView.getState().open(groupNumber, look === "similar" ? "similar" : "left");
    },
    [lookByGroup]
  );
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Enter" || e.repeat || e.defaultPrevented) return;
      if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
      if (e.target !== document.body && e.target !== list.current) return;
      if (groupAtCursor === null || document.querySelector(LAYERS)) return;
      e.preventDefault();
      open(groupAtCursor);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [list, groupAtCursor, open]);
  return open;
}
