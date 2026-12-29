// The simple way: one step at a time. All steps show the numbers of one result.

import { useEffect, type KeyboardEvent } from "react";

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

/** A held key must not press the next button as well. */
function onlyOnce(event: KeyboardEvent) {
  const isPress = event.key === "Enter" || event.key === " ";
  if (event.repeat && isPress && !(event.target instanceof HTMLInputElement)) event.preventDefault();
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

export function SimpleView({ isTextReady = true }: { isTextReady?: boolean }) {
  const step = useSimple((s) => s.step);
  const result = useSimple((s) => s.result);
  useEffect(() => {
    if (useSimple.getState().step === "wait") void useSimple.getState().open();
  }, []);
  return (
    <div className="simple" data-testid={SIMPLE_VIEW} data-step={step} onKeyDownCapture={onlyOnce}>
      <CurrentStep isTextReady={isTextReady} />
      {result !== null && <ClearQuestion result={result} />}
    </div>
  );
}
