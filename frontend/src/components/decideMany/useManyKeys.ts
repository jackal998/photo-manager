// The keyboard of "Decide many at once". The keys mean what they mean in "Decide one by
// one", for a page in place of a group; those that choose single pictures do nothing.

import { useEffect, useRef, type RefObject } from "react";

import { isAtButton, isLayerOnTop } from "@/components/decide/useDecideKeys";
import type { CloseUpControls } from "@/components/decide/CloseUp";
import { commandFor, mayRepeat, type Arrow, type Command } from "@/lib/decide/keys";
import { useDecideMany } from "@/store/decideMany";

/** What the keys need from what is on the screen now. */
export interface ManyOnScreen {
  /** The frame goes to the group, or in the closer look to the picture, beside it. */
  goInDirection(to: Arrow): void;
  toggleCloseUp(): void;
  closeUp: CloseUpControls | null;
}

function run(command: Command, screen: ManyOnScreen): void {
  const many = useDecideMany.getState();
  const { closer, cursor } = many.session;
  switch (command.do) {
    case "enter":
      return many.accept();
    case "undo":
      return closer === null ? many.undo() : undefined;
    case "go":
      return screen.goInDirection(command.to);
    case "move":
      return screen.closeUp?.move(command.to);
    case "zoom":
      return screen.closeUp?.zoom(command.in);
    case "close-up":
      return closer === null ? many.lookCloser(cursor) : screen.toggleCloseUp();
    case "next":
    case "previous":
      return many.go(command.do);
    case "keys":
      return many.showKeys(true);
    case "back":
      return many.back();
    // 1 to 9, A, D and K: that is done one by one.
  }
}

/** In the keys panel only Enter and Esc do something: they close it. */
function runInPanel(e: KeyboardEvent): void {
  if (e.key === "Tab") return;
  e.preventDefault();
  if (!e.repeat && (e.key === "Enter" || e.key === "Escape")) {
    useDecideMany.getState().showKeys(false);
  }
}

export function useManyKeys(root: RefObject<HTMLElement | null>, screen: ManyOnScreen): void {
  const now = useRef(screen);
  useEffect(() => {
    now.current = screen;
  });
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || isLayerOnTop(root.current)) return;
      const { session, toggle } = useDecideMany.getState();
      if (session.isKeysOpen) return runInPanel(e);
      if ((e.key === "Enter" || e.key === " ") && isAtButton(e.target)) {
        // The browser presses the button again and again while the key is held.
        if (e.repeat) e.preventDefault();
        return;
      }
      const command = commandFor(e);
      if (command !== null || e.key === " ") e.preventDefault();
      if (e.key === " " && !e.repeat && !e.ctrlKey && !e.altKey && !e.metaKey) {
        toggle(session.cursor);
        return;
      }
      if (command === null || (e.repeat && !mayRepeat(command))) return;
      run(command, now.current);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [root]);
}
