// A button that is clicked with the mouse does not keep the focus.
//
// Enter opens "Decide one by one" at the row with the frame. A button that kept
// the focus after a click would take that Enter and be pressed a second time. So
// the focus stays where it was before the click; Tab still leads to every button,
// and there Enter and Space press it.

import { useEffect } from "react";

/** These manage their own focus. */
const LAYERS = '[role="dialog"], [role="alertdialog"], [role="menu"]';
const TREE = '[role="tree"]';

const isTextField = (element: Element | null) =>
  element instanceof HTMLElement &&
  (element.isContentEditable || element.matches("input, textarea, select"));

/** Where the focus belongs after this click; null: nowhere in particular. */
function placeFor(button: Element): HTMLElement | null {
  const active = document.activeElement;
  const tree = button.closest<HTMLElement>(TREE);
  // The arrow keys go on in the list after a click in it.
  if (tree !== null && !tree.contains(active)) return tree;
  // A click on a button ends typing, as it always did.
  if (!(active instanceof HTMLElement) || active === document.body) return null;
  return isTextField(active) ? null : active;
}

function goTo(place: HTMLElement | null): void {
  if (place?.isConnected) place.focus({ preventScroll: true });
  else if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
}

export function useClickKeepsFocus(): void {
  useEffect(() => {
    let clicked: { button: Element; place: HTMLElement | null } | null = null;

    const onMouseDown = (e: MouseEvent) => {
      const target = e.target instanceof Element ? e.target : null;
      const button = target?.closest("button") ?? null;
      if (button === null || button.closest(LAYERS)) return;
      const place = placeFor(button);
      clicked = { button, place };
      e.preventDefault();
      if (document.activeElement !== place) goTo(place);
    };
    // A menu gives the focus to its button when it closes.
    const onFocusIn = (e: FocusEvent) => {
      if (clicked !== null && e.target === clicked.button) goTo(clicked.place);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Tab") clicked = null;
    };

    document.addEventListener("mousedown", onMouseDown, true);
    document.addEventListener("focusin", onFocusIn);
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("mousedown", onMouseDown, true);
      document.removeEventListener("focusin", onFocusIn);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, []);
}
