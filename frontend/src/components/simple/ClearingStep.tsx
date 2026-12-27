// Step 5, after the answer: the files go.

import { useEffect } from "react";

import { count, size } from "@/lib/simple/format";
import { useSimple } from "@/store/simple";
import { SIMPLE_BAR, SIMPLE_STOP } from "@/testids";
import { Bar, Heading, Sure, TopBar } from "./parts";
import { useSimpleText } from "./useSimpleText";

export function ClearingStep() {
  const { say } = useSimpleText();
  const clearing = useSimple((s) => s.clearing);
  const isStopping = useSimple((s) => s.isStopping);
  const stopClearing = useSimple((s) => s.stopClearing);
  const done = clearing?.done ?? 0;
  const total = clearing?.total ?? 0;

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  return (
    <>
      <TopBar hasAll={false} />
      <main className="main">
        <div className="col nar" style={{ gap: 28, paddingTop: 120 }}>
          <Heading>{say("run_h")}</Heading>
          <div className="flex flex-col" style={{ gap: 10 }}>
            <div className="flex" style={{ fontSize: 18, lineHeight: "26px" }}>
              <b className="sp">{say("run_n", { a: count(done), b: count(total) })}</b>
              <span>{say("run_b", { size: size(clearing?.bytes ?? 0) })}</span>
            </div>
            <Bar share={total > 0 ? done / total : 0} isThick testId={SIMPLE_BAR} />
          </div>
          <Sure className="ok lead">{say("run_note")}</Sure>
          <div className="flex flex-wrap items-center gap-4">
            <button
              type="button"
              className="bt"
              data-testid={SIMPLE_STOP}
              disabled={isStopping}
              onClick={stopClearing}
            >
              {say(isStopping ? "run_stopping" : "run_stop")}
            </button>
            <span className="dim">{say("run_stop_d")}</span>
          </div>
        </div>
      </main>
    </>
  );
}
