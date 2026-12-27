// Step 2: while the app looks.

import { useEffect, useRef, useState } from "react";

import { count, timeLeft, timeSoFar } from "@/lib/simple/format";
import {
  newSearch,
  readOf,
  secondsLeft,
  steadyTime,
  type SearchProgress,
  type ShownTime,
} from "@/lib/simple/progress";
import { useSimple } from "@/store/simple";
import { SIMPLE_BAR, SIMPLE_STOP, SIMPLE_STOP_NO, SIMPLE_STOP_YES } from "@/testids";
import { Bar, Glyph, Heading, Sure, TopBar } from "./parts";
import { SimpleDialog } from "./SimpleDialog";
import { useSimpleText } from "./useSimpleText";

const STAGES = ["scan_s1", "scan_s2", "scan_s3", "scan_s4"] as const;

function useSecond(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

/** How far the stage is, in words and as a share; a stage may know neither. */
function stateOf(search: SearchProgress): { share: number | null; done: number; total: number } {
  if (search.stage === 2) {
    const { done, total } = readOf(search);
    return { share: total > 0 ? done / total : null, done, total };
  }
  return { share: search.stage === 3 ? search.compared : null, done: 0, total: 0 };
}

export function LookingStep() {
  const { say } = useSimpleText();
  const now = useSecond();
  const [first] = useState(() => newSearch(Date.now()));
  const search = useSimple((s) => s.search) ?? first;
  const isStopping = useSimple((s) => s.isStopping);
  const stopSearch = useSimple((s) => s.stopSearch);
  const [isAsking, setIsAsking] = useState(false);

  const shown = useRef<ShownTime | null>(null);
  const seconds = secondsLeft(search, now);
  shown.current = seconds === null ? null : steadyTime(shown.current, seconds, now);
  const { share, done, total } = stateOf(search);

  return (
    <>
      <TopBar hasAll={false} />
      <main className="main">
        <div className="col nar" style={{ paddingTop: 72 }}>
          <div>
            <Heading>{say("scan_h")}</Heading>
            <p className="lead" style={{ marginTop: 4 }}>
              <b>
                {shown.current === null
                  ? say("scan_left_no")
                  : say("scan_left", { t: timeLeft(shown.current.seconds, say) })}
              </b>
              <span className="dim">
                {" · "}
                {say("scan_for", { t: timeSoFar((now - search.startedAt) / 1000, say) })}
              </span>
            </p>
          </div>
          <div className="bx overflow-hidden">
            {STAGES.map((name, at) => {
              const stage = at + 1;
              const isPast = stage < search.stage;
              const isNow = stage === search.stage;
              return (
                <div
                  key={name}
                  className={`stg ${isPast ? "past" : isNow ? "now" : "dim"}`}
                  aria-current={isNow ? "step" : undefined}
                >
                  <span className="ic">
                    <Glyph name={isPast ? "tick" : isNow ? "ring" : "waiting"} size={16} />
                  </span>
                  <span className="sp">{say(name)}</span>
                  {stage === 1 && (isPast || isNow) ? (
                    <span className={isPast ? "dim" : undefined}>
                      {say("scan_found", { n: isPast ? Math.max(search.found, search.read.total) : search.found })}
                    </span>
                  ) : isPast ? (
                    <span className="sr-only">{say("scan_done")}</span>
                  ) : isNow ? (
                    stage === 2 && total > 0 && <span>{say("scan_of", { a: count(done), b: count(total) })}</span>
                  ) : (
                    <span>{say("scan_wait")}</span>
                  )}
                  {isNow && share !== null && <Bar share={share} testId={SIMPLE_BAR} />}
                </div>
              );
            })}
          </div>
          <p className="sr-only" role="status">
            {say(STAGES[search.stage - 1])}
          </p>
          <Sure className="ok lead">{say("scan_note")}</Sure>
          <div>
            <button
              type="button"
              className="bt"
              data-testid={SIMPLE_STOP}
              disabled={isStopping}
              onClick={() => setIsAsking(true)}
            >
              {isStopping ? say("wait") : say("scan_stop")}
            </button>
          </div>
        </div>
      </main>
      <SimpleDialog
        isOpen={isAsking}
        onClose={() => setIsAsking(false)}
        title={say("scan_stop_h")}
        buttons={(first) => (
          <>
            <button
              ref={first}
              type="button"
              className="bt"
              data-testid={SIMPLE_STOP_NO}
              onClick={() => setIsAsking(false)}
            >
              {say("scan_stop_no")}
            </button>
            <button
              type="button"
              className="bt"
              data-testid={SIMPLE_STOP_YES}
              onClick={() => {
                setIsAsking(false);
                void stopSearch();
              }}
            >
              {say("scan_stop_yes")}
            </button>
          </>
        )}
      >
        <p className="lead">{say("scan_stop_p")}</p>
      </SimpleDialog>
    </>
  );
}
