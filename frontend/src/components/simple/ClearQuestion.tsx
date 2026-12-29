// Step 5: the one question before anything goes.

import { useEffect, useMemo } from "react";

import { agreed, isShort, questionOf } from "@/lib/simple/question";
import type { Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_NOT_NOW, SIMPLE_QUESTION, SIMPLE_YES } from "@/testids";
import { Glyph, Sure } from "./parts";
import { SimpleDialog } from "./SimpleDialog";
import { titleOf, yesOf } from "./questionText";
import { useSimpleText } from "./useSimpleText";
import { useTicks } from "./useTicks";
import { WhereFilesGo } from "./WhereFilesGo";

export function ClearQuestion({ result }: { result: Overview }) {
  const { say } = useSimpleText();
  const isAsking = useSimple((s) => s.isAsking);
  const ask = useSimple((s) => s.ask);
  const clear = useSimple((s) => s.clear);
  const rooms = useSimple((s) => s.rooms);
  const followBins = useSimple((s) => s.followBins);
  const question = useMemo(() => questionOf(result, rooms ?? {}), [result, rooms]);
  const { ticked, onTick, forget } = useTicks(question);
  const yes = agreed(question, ticked);
  const { mode } = question;
  const isLooking = rooms === null || result.rest !== null;

  // Back from the window of the Recycle Bin: there may be room now, or the drive answers.
  const isWaiting = isShort(question);
  useEffect(() => {
    if (!isAsking || !isWaiting) return undefined;
    const look = () => void followBins();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [isAsking, isWaiting, followBins]);

  // However it was closed: the next question starts without a tick.
  if (!isAsking && ticked.size > 0) forget();
  const close = () => ask(false);

  return (
    <SimpleDialog
      isOpen={isAsking}
      onClose={close}
      title={isLooking ? say("conf_look") : titleOf(question, say)}
      lead={mode === "multi" && !isLooking ? say("conf_multi_p", { k: question.drives }) : undefined}
      testId={SIMPLE_QUESTION}
      buttons={(first) => (
        <>
          <button ref={first} type="button" className="bt" data-testid={SIMPLE_NOT_NOW} onClick={close}>
            {say("conf_no")}
          </button>
          <button
            type="button"
            className="bt red"
            data-testid={SIMPLE_YES}
            disabled={yes.files === 0 || isLooking}
            onClick={() => void clear(yes)}
          >
            <Glyph name="go" size={16} />
            {isLooking ? say("conf_bin_yes") : yesOf(question, yes, say)}
          </button>
        </>
      )}
    >
      {!isLooking && (
        <>
          <WhereFilesGo question={question} ticked={ticked} onTick={onTick} />
          {question.files === 0 ? null : mode === "multi" ? (
            <Sure>{say("conf_copy")}</Sure>
          ) : (
            <div className="line">
              <span className="g ok-g">
                <Glyph name="tick" size={18} />
              </span>
              <p className="lead">{say("conf_copy")}</p>
            </div>
          )}
        </>
      )}
    </SimpleDialog>
  );
}
