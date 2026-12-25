// A video player keeps the keyboard only when Tab led to it. One that was clicked
// gives it back to the view, so the next Enter still means "save this choice".
//
// The buttons of a player are inside the browser: a click on one of them sends no
// mouse event, only the focus one.

import { useEffect, type RefObject } from "react";

export function usePlayerFocus(root: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const view = root.current;
    if (view === null) return;
    // The focus moves right after the key event, before any timer.
    let isTab = false;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      isTab = true;
      setTimeout(() => {
        isTab = false;
      });
    };
    const onFocusIn = (e: FocusEvent) => {
      // From nowhere: the user came back to this window, and it is where it was.
      if (isTab || e.relatedTarget === null) return;
      if (e.target instanceof HTMLVideoElement) view.focus();
    };
    document.addEventListener("keydown", onKeyDown, true);
    view.addEventListener("focusin", onFocusIn);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      view.removeEventListener("focusin", onFocusIn);
    };
  }, [root]);
}
