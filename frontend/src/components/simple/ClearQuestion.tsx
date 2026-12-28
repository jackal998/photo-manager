// Step 5: the one question before anything goes.

import { useEffect, useMemo, useState } from "react";

import { openRecycleBin } from "@/api/client";
import { size } from "@/lib/simple/format";
import { agreed, questionOf, type Row } from "@/lib/simple/question";
import type { Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_GONE_TICK, SIMPLE_NO_ROOM, SIMPLE_NOT_NOW, SIMPLE_QUESTION, SIMPLE_YES } from "@/testids";
import { Glyph, Sure } from "./parts";
import { SimpleDialog } from "./SimpleDialog";
import { useSimpleText } from "./useSimpleText";

const NONE: ReadonlySet<string> = new Set();

/** What has to wait, why, and the one thing the user can do about it. */
function Waiting({ rows, why }: { rows: Row[]; why: "room" | "unsaid" | "away" }) {
  const { say, drives } = useSimpleText();
  return (
    <div className="nb" data-testid={SIMPLE_NO_ROOM}>
      <Glyph name="info" size={22} />
      <div className="flex flex-col" style={{ gap: 6 }}>
        <b className="text-[15px]">
          {say(`conf_${why}_h`, { n: rows.reduce((sum, row) => sum + row.files, 0) })}
        </b>
        {rows.map((row) => (
          <p key={row.drives[0]}>
            {drives(row.drives)} · {say("conf_n", { n: row.files, size: size(row.bytes) })}
          </p>
        ))}
        <p>{say(why === "room" ? "conf_room_d" : "conf_unsaid_d")}</p>
        <div hidden={why !== "room"}>
          <button type="button" className="bt sm" onClick={() => void openRecycleBin().catch(() => undefined)}>
            {say("done_bin_btn")}
          </button>
        </div>
      </div>
    </div>
  );
}

export function ClearQuestion({ result }: { result: Overview }) {
  const { say, drives } = useSimpleText();
  const isAsking = useSimple((s) => s.isAsking);
  const ask = useSimple((s) => s.ask);
  const clear = useSimple((s) => s.clear);
  const rooms = useSimple((s) => s.rooms);
  const followBins = useSimple((s) => s.followBins);
  const [ticked, setTicked] = useState(NONE);
  const question = useMemo(() => questionOf(result, rooms ?? {}), [result, rooms]);
  const yes = agreed(question, ticked);
  const { mode, waiting, unknown, away } = question;
  const isLooking = rooms === null || result.rest !== null;

  // Back from the window of the Recycle Bin: there may be room now, or the drive answers.
  const isShort = waiting.length + unknown.length + away.length > 0;
  useEffect(() => {
    if (!isAsking || !isShort) return undefined;
    const look = () => void followBins();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [isAsking, isShort, followBins]);

  // However it was closed: the next question starts without a tick.
  if (!isAsking && ticked !== NONE) setTicked(NONE);
  const close = () => ask(false);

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
      title={isLooking ? say("conf_look") : question.files === 0 ? say(waiting.length > 0 ? "conf_full_h" : "conf_not_h") : title}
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
            {isLooking || question.files === 0 ? say("conf_bin_yes") : button}
          </button>
        </>
      )}
    >
      {!isLooking && (
        <>
          {mode === "bin" && question.files > 0 && (
            <div className="line">
              <Glyph name="bin" size={28} />
              <p className="lead">{say("conf_bin_p", inAll)}</p>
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
              {question.bins.map((one) => row(one, "bin", say("conf_r_bin")))}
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
          {waiting.length > 0 && <Waiting rows={waiting} why="room" />}
          {unknown.length > 0 && <Waiting rows={unknown} why="unsaid" />}
          {away.length > 0 && <Waiting rows={away} why="away" />}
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
