// The simple way: one step at a time. All steps show the numbers of one result.

import { useEffect, useState, type KeyboardEvent } from "react";

import { useSimple } from "@/store/simple";
import { SIMPLE_VIEW } from "@/testids";
import { ClearingStep } from "./ClearingStep";
import { ClearQuestion } from "./ClearQuestion";
import { DoneStep } from "./DoneStep";
import { FoundStep, NothingStep } from "./FoundStep";
import { LookingStep } from "./LookingStep";
import { LookStep } from "./LookStep";
import "./simple.css";
import { OlderStep } from "./OlderStep";
import { StartStep } from "./StartStep";
import { useSimpleText } from "./useSimpleText";

/** A held key must not press the next button as well. */
function onlyOnce(event: KeyboardEvent) {
  const isPress = event.key === "Enter" || event.key === " ";
  if (event.repeat && isPress && !(event.target instanceof HTMLInputElement)) event.preventDefault();
}

function readWhereNumbersAre() {
  const { step, isAsking, refresh } = useSimple.getState();
  const hasResult =
    step === "older" || step === "found" || step === "nothing" || step === "look" || step === "done";
  if (hasResult && !isAsking) void refresh();
}

function CurrentStep({ isTextReady }: { isTextReady: boolean }) {
  const step = useSimple((s) => s.step);
  const result = useSimple((s) => s.result);
  if (step === "looking") return <LookingStep />;
  if (step === "clearing") return <ClearingStep />;
  if (step === "wait" || !isTextReady) return <header className="top" />;
  if (step === "start" || result === null) return <StartStep />;
  if (step === "older") return <OlderStep result={result} />;
  if (step === "look") return <LookStep result={result} />;
  if (step === "nothing") return <NothingStep result={result} />;
  if (step === "done" && result.last !== null) return <DoneStep result={result} last={result.last} />;
  return <FoundStep result={result} />;
}

const WAIT_MS = 300;

/** The page has nothing to show yet. That is said only when it takes long. */
export function Wait() {
  const { say } = useSimpleText();
  const [isLong, setIsLong] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setIsLong(true), WAIT_MS);
    return () => clearTimeout(timer);
  }, []);
  return (
    <p className="simple-wait" role="status">
      {isLong && say("wait")}
    </p>
  );
}

export function SimpleView({ isTextReady = true }: { isTextReady?: boolean }) {
  const step = useSimple((s) => s.step);
  const result = useSimple((s) => s.result);
  const isOld = useSimple((s) => s.isOld);
  useEffect(() => {
    if (useSimple.getState().step === "wait") void useSimple.getState().open();
    // Another window may have changed the list.
    window.addEventListener("focus", readWhereNumbersAre);
    return () => window.removeEventListener("focus", readWhereNumbersAre);
  }, []);
  // Old numbers are not seen, but the heading can have the focus.
  return (
    <>
      <div
        className="simple"
        data-testid={SIMPLE_VIEW}
        data-step={step}
        aria-busy={isOld}
        style={isOld ? { opacity: 0, pointerEvents: "none" } : undefined}
        onKeyDownCapture={onlyOnce}
      >
        <CurrentStep isTextReady={isTextReady} />
        {result !== null && <ClearQuestion result={result} />}
      </div>
      {isTextReady && (isOld || step === "wait") && <Wait />}
    </>
  );
}
