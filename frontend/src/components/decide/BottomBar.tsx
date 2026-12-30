// What can be done with this group. Each button does the same as its key.

import { enterText, keepAllText, markedTexts } from "@/lib/decide/counts";
import type { Choice, DecideGroup } from "@/lib/decide/types";
import { useDecideKeysPanel } from "@/store/decideKeysPanel";
import { useDecideView } from "@/store/decideView";
import {
  DECIDE_CLOSE_UP_BTN,
  DECIDE_ENTER,
  DECIDE_KEEP_ALL,
  DECIDE_KEYS_BTN,
  DECIDE_NEXT,
  DECIDE_PREVIOUS,
  DECIDE_UNDO,
} from "@/testids";
import { KeyButton } from "./parts";
import { useCanUndo } from "./useCanUndo";
import { useDecideText } from "./useDecideText";

interface BottomBarProps {
  group: DecideGroup;
  choice: Choice;
  /** Photos of different moments, and nothing else is open in the group. */
  isSimilar: boolean;
  /** Null: every file of the group is a video, and those have no close-up. */
  onCloseUp: (() => void) | null;
}

export function BottomBar({ group, choice, isSimilar, onCloseUp }: BottomBarProps) {
  const { say, render } = useDecideText();
  const isArmed = useDecideView((s) => s.session.isArmed);
  const isCloseUp = useDecideView((s) => s.session.closeUp !== null);
  const { decide, undo, next, previous } = useDecideView.getState();
  const showKeys = useDecideKeysPanel((s) => s.show);
  const canUndo = useCanUndo();
  const marked = isSimilar ? markedTexts(group, choice) : null;
  return (
    <div className="flex h-[60px] flex-shrink-0 items-center gap-2 border-t border-group-line bg-toolbar px-3">
      <KeyButton
        cap="Enter"
        tone={isArmed ? "armed" : "primary"}
        data-testid={DECIDE_ENTER}
        onClick={() => decide("enter")}
      >
        {render(marked?.enter ?? enterText(group, choice, isArmed))}
      </KeyButton>
      <KeyButton
        cap="A"
        className="font-semibold"
        data-testid={DECIDE_KEEP_ALL}
        onClick={() => decide("keep-all")}
      >
        {render(marked?.keepAll ?? keepAllText(group.items))}
      </KeyButton>
      <span className="min-w-0 flex-1" />
      <KeyButton cap="U" disabled={!canUndo} data-testid={DECIDE_UNDO} onClick={() => undo()}>
        {say("button.undo")}
      </KeyButton>
      <KeyButton
        cap="C"
        disabled={onCloseUp === null}
        data-testid={DECIDE_CLOSE_UP_BTN}
        onClick={() => onCloseUp?.()}
      >
        {say(isCloseUp ? "button.whole" : "button.close_up")}
      </KeyButton>
      <KeyButton cap="P" data-testid={DECIDE_PREVIOUS} onClick={previous}>
        {say("button.previous")}
      </KeyButton>
      <KeyButton cap="N" data-testid={DECIDE_NEXT} onClick={next}>
        {say("button.next")}
      </KeyButton>
      <KeyButton cap="?" tone="quiet" data-testid={DECIDE_KEYS_BTN} onClick={showKeys}>
        {say("button.keys")}
      </KeyButton>
    </div>
  );
}
