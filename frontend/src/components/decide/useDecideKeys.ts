// The keyboard of the view. On the document, because the user looks at pictures
// and not at what has the focus; and off while anything lies on top of the view.

import { useEffect, useRef, type RefObject } from "react";

import { keepOnly, toggle, withMark } from "@/lib/decide/choice";
import { commandFor, mayRepeat, type Arrow, type Command } from "@/lib/decide/keys";
import { useDecideKeysPanel } from "@/store/decideKeysPanel";
import { useDecideView } from "@/store/decideView";
import type { CloseUpControls } from "./CloseUp";

const LAYERS = '[role="dialog"], [role="alertdialog"], [role="menu"]';

/** What the keys need from what is on the screen now. */
export interface OnScreen {
  /** The pictures by number; empty when no group is open. */
  paths: readonly string[];
  goInDirection(to: Arrow): void;
  toggleCloseUp(): void;
  closeUp: CloseUpControls | null;
}

export const isLayerOnTop = (root: HTMLElement | null) =>
  [...document.querySelectorAll(LAYERS)].some((layer) => layer !== root);

/**
 * A button that Tab led to: Enter and Space press it, as everywhere. The buttons
 * of a player are inside the browser; a key on one of them says it is on the video.
 */
export const isAtButton = (target: EventTarget | null) =>
  target instanceof Element && target.closest("button, video") !== null;

function run(command: Command, screen: OnScreen): void {
  const view = useDecideView.getState();
  const { cursor, closeUp } = view.session;
  const pathOf = (number: number) => screen.paths[number - 1] ?? "";
  switch (command.do) {
    case "enter":
      return view.decide("enter");
    case "keep-all":
      return view.decide("keep-all");
    case "undo":
      return view.undo();
    case "toggle":
      return view.change((choice) =>
        choice.has(pathOf(command.number)) ? toggle(choice, pathOf(command.number)) : choice
      );
    case "keep-only":
      return view.change((choice) => keepOnly(choice, pathOf(command.number)));
    case "mark":
      return view.change((choice) => withMark(choice, cursor, command.mark));
    case "go":
      return screen.goInDirection(command.to);
    case "move":
      return screen.closeUp?.move(command.to);
    case "zoom":
      return screen.closeUp?.zoom(command.in);
    case "close-up":
      return screen.toggleCloseUp();
    case "next":
      return view.next();
    case "previous":
      return view.previous();
    case "keys":
      return useDecideKeysPanel.getState().show();
    case "back":
      return closeUp === null ? view.close() : view.setCloseUp(null);
  }
}

/** In the keys panel only Enter and Esc do something: they close it. */
function runInPanel(e: KeyboardEvent): void {
  if (e.key === "Tab") return;
  e.preventDefault();
  if (!e.repeat && (e.key === "Enter" || e.key === "Escape")) {
    useDecideKeysPanel.getState().hide();
  }
}

const MODIFIERS = new Set(["Shift", "Control", "Alt", "Meta"]);

export function useDecideKeys(root: RefObject<HTMLElement | null>, screen: OnScreen): void {
  const now = useRef(screen);
  useEffect(() => {
    now.current = screen;
  });
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || isLayerOnTop(root.current)) return;
      // One video fills the screen: the user sees nothing of the group.
      if (document.fullscreenElement) return;
      const { state } = useDecideKeysPanel.getState();
      if (state === "first" || state === "open") return runInPanel(e);

      if (e.key !== "Enter" && !MODIFIERS.has(e.key)) useDecideView.getState().disarm();
      if ((e.key === "Enter" || e.key === " ") && isAtButton(e.target)) {
        // The browser presses the button again and again while the key is held.
        if (e.repeat) e.preventDefault();
        return;
      }
      const command = commandFor(e);
      // Space does nothing here, so it must not scroll or play a video either.
      if (command !== null || e.key === " ") e.preventDefault();
      if (command === null || (e.repeat && !mayRepeat(command))) return;
      run(command, now.current);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [root]);
}
