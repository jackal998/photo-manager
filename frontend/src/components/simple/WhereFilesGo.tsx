// What becomes of the files on each drive: the middle of the question of the simple way, and
// of the one that Execute asks.

import { openRecycleBin } from "@/api/client";
import { size } from "@/lib/simple/format";
import type { Question, Row } from "@/lib/simple/question";
import { SIMPLE_AWAY, SIMPLE_GONE_TICK, SIMPLE_NO_ROOM } from "@/testids";
import { Glyph } from "./parts";
import "./simple.css";
import { useSimpleText } from "./useSimpleText";

/** What has to wait, why, and the one thing the user can do about it. */
function Waiting({ rows, why }: { rows: Row[]; why: "room" | "unsaid" | "large" | "away" | "missed" }) {
  const { say, drives } = useSimpleText();
  return (
    <div className="nb" data-testid={why === "away" || why === "missed" ? SIMPLE_AWAY : SIMPLE_NO_ROOM}>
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
        <p>{say(why === "away" ? "conf_unsaid_d" : `conf_${why}_d`)}</p>
        <div hidden={why !== "room"}>
          <button type="button" className="bt sm" onClick={() => void openRecycleBin().catch(() => undefined)}>
            {say("done_bin_btn")}
          </button>
        </div>
      </div>
    </div>
  );
}

interface WhereFilesGoProps {
  question: Question;
  /** The drives without a bin where the user agreed that files are gone for good. */
  ticked: ReadonlySet<string>;
  onTick(ticked: ReadonlySet<string>): void;
}

export function WhereFilesGo({ question, ticked, onTick }: WhereFilesGoProps) {
  const { say, drives } = useSimpleText();
  const { mode, waiting, unknown, large, away, missed } = question;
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
                    onTick(new Set(isTicked ? [...ticked].filter((other) => other !== drive) : [...ticked, drive]))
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
      {large.length > 0 && <Waiting rows={large} why="large" />}
      {away.length > 0 && <Waiting rows={away} why="away" />}
      {missed.length > 0 && <Waiting rows={missed} why="missed" />}
    </>
  );
}
