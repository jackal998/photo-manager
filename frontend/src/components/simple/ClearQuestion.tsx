// Step 5: the one question before anything goes.

import { useEffect, useMemo, useState } from "react";

import { agreed, questionOf } from "@/lib/simple/question";
import type { Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_NOT_NOW, SIMPLE_QUESTION, SIMPLE_YES } from "@/testids";
import { Glyph, Sure } from "./parts";
import { SimpleDialog } from "./SimpleDialog";
import { titleOf, yesOf } from "./questionText";
import { useSimpleText } from "./useSimpleText";
import { WhereFilesGo } from "./WhereFilesGo";

const NONE: ReadonlySet<string> = new Set();

export function ClearQuestion({ result }: { result: Overview }) {
  const { say } = useSimpleText();
  const isAsking = useSimple((s) => s.isAsking);
  const ask = useSimple((s) => s.ask);
  const clear = useSimple((s) => s.clear);
  const rooms = useSimple((s) => s.rooms);
  const followBins = useSimple((s) => s.followBins);
  const [ticked, setTicked] = useState(NONE);
  const question = useMemo(() => questionOf(result, rooms ?? {}), [result, rooms]);
  const yes = agreed(question, ticked);
  const { mode, waiting, unknown } = question;
  const isLooking = rooms === null;

  // Back from the window of the Recycle Bin: there may be room now.
  const isShort = waiting.length + unknown.length > 0;
  useEffect(() => {
    if (!isAsking || !isShort) return undefined;
    const look = () => void followBins();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [isAsking, isShort, followBins]);

  const close = () => {
    setTicked(NONE);
    ask(false);
  };
  const start = () => {
    setTicked(NONE);
    void clear(yes);
  };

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
            onClick={start}
          >
            <Glyph name="go" size={16} />
            {isLooking ? say("conf_bin_yes") : yesOf(question, yes, say)}
          </button>
        </>
      )}
    >
      {!isLooking && (
        <>
          <WhereFilesGo question={question} ticked={ticked} onTick={setTicked} />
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
