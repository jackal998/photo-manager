// Step 5: the one question before anything goes.

import { useMemo, useState } from "react";

import { size, sizeAtMost } from "@/lib/simple/format";
import { totalsOf } from "@/lib/simple/numbers";
import { agreed, questionOf, type Row } from "@/lib/simple/question";
import type { Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_GONE_TICK, SIMPLE_NOT_NOW, SIMPLE_QUESTION, SIMPLE_YES } from "@/testids";
import { Glyph, Sure } from "./parts";
import { SimpleDialog } from "./SimpleDialog";
import { useSimpleText } from "./useSimpleText";

const NONE: ReadonlySet<string> = new Set();

export function ClearQuestion({ result }: { result: Overview }) {
  const { say, drives } = useSimpleText();
  const isAsking = useSimple((s) => s.isAsking);
  const ask = useSimple((s) => s.ask);
  const clear = useSimple((s) => s.clear);
  const [ticked, setTicked] = useState(NONE);
  const question = useMemo(() => questionOf(totalsOf(result).drives, result.drives), [result]);
  const yes = agreed(question, ticked);
  const { mode } = question;

  const close = () => {
    setTicked(NONE);
    ask(false);
  };
  const start = () => {
    setTicked(NONE);
    void clear(yes);
  };

  const one = { n: question.files };
  const title = {
    bin: say("conf_bin_h", one),
    nas: say("conf_nas_h", one),
    gone: say("conf_gone_h", one),
    multi: say("conf_multi_h"),
  }[mode];
  const button = {
    bin: say("conf_bin_yes"),
    nas: say("conf_nas_yes"),
    gone: say("conf_gone_yes", { n: yes.files }),
    multi:
      yes.forGood > 0
        ? say(yes.files === yes.forGood ? "conf_gone_yes" : "conf_multi_yes2", { n: yes.files, m: yes.forGood })
        : say("conf_multi_yes", { n: yes.files }),
  }[mode];
  const inAll = { size: size(question.bytes) };
  const holds = question.bins[0]?.holds ?? null;

  const row = (row: Row, glyph: "bin" | "nas", about: string) => (
    <div key={row.drives[0]} className="row">
      <Glyph name={glyph} size={24} />
      <div className="t">
        <div className="hd">
          <b>{drives(row.drives)}</b>
          <span>{say("conf_n", { n: row.files, size: size(row.bytes) })}</span>
        </div>
        <p>{about}</p>
      </div>
    </div>
  );

  return (
    <SimpleDialog
      isOpen={isAsking}
      onClose={close}
      title={title}
      lead={mode === "multi" ? say("conf_multi_p", { k: question.drives }) : undefined}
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
            disabled={yes.files === 0}
            onClick={start}
          >
            <Glyph name="go" size={16} />
            {button}
          </button>
        </>
      )}
    >
      {mode === "bin" && (
        <div className="line">
          <Glyph name="bin" size={28} />
          <p className="lead">{say(holds === null ? "conf_bin_p" : "conf_part_p", inAll)}</p>
        </div>
      )}
      {mode === "bin" && holds !== null && (
        <div className="nb">
          <Glyph name="info" size={22} />
          <div>
            <b className="text-[15px]">{say("conf_part_h")}</b>
            <p>{say("conf_part_d", { size: sizeAtMost(holds) })}</p>
          </div>
        </div>
      )}
      {mode === "nas" && (
        <div className="line">
          <Glyph name="nas" size={28} />
          <p className="lead">{say("conf_nas_p", inAll)}</p>
        </div>
      )}
      {mode === "multi" && question.bins.length + question.nas.length > 0 && (
        <div className="rows">
          {question.bins.map((one) =>
            row(
              one,
              "bin",
              one.holds === null ? say("conf_r_bin") : say("conf_r_part", { size: sizeAtMost(one.holds) })
            )
          )}
          {question.nas.map((one) => row(one, "nas", say("conf_r_nas")))}
        </div>
      )}
      {question.gone.map((one) => {
        const [drive] = one.drives;
        const isTicked = ticked.has(drive);
        return (
          <div key={drive} className="gone">
            <Glyph name="go" size={22} />
            <div>
              <b style={{ fontSize: 16, lineHeight: "24px" }}>{say("conf_g_h", { name: drives(one.drives) })}</b>
              <p style={{ fontSize: 15, lineHeight: "22px" }}>
                {say("conf_g_p", { n: one.files, size: size(one.bytes) })}
              </p>
              <label className="tick">
                <input
                  type="checkbox"
                  data-testid={SIMPLE_GONE_TICK}
                  checked={isTicked}
                  onChange={() =>
                    setTicked(new Set(isTicked ? [...ticked].filter((other) => other !== drive) : [...ticked, drive]))
                  }
                />
                {mode === "gone" && question.gone.length === 1
                  ? say("conf_gone_tick")
                  : say("conf_g_tick", { n: one.files })}
              </label>
              {!isTicked && (
                <div className="dim" style={{ paddingLeft: 34, marginTop: -6 }}>
                  {say("conf_g_off")}
                </div>
              )}
            </div>
          </div>
        );
      })}
      {mode === "multi" ? (
        <Sure>{say("conf_copy")}</Sure>
      ) : (
        <div className="line">
          <span className="g ok-g">
            <Glyph name="tick" size={18} />
          </span>
          <p className="lead">{say("conf_copy")}</p>
        </div>
      )}
    </SimpleDialog>
  );
}
