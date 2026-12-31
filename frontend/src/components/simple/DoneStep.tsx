// Step 6: what went, what did not, and the one step that is still open.

import { useMemo } from "react";

import { openRecycleBin } from "@/api/client";
import type { TextKey } from "@/lib/simple/english";
import { count, size } from "@/lib/simple/format";
import { doneHeading } from "@/lib/simple/looking";
import { bytesInBins, totalsOf } from "@/lib/simple/numbers";
import type { Cleared, Overview, Reason } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_GO_ON, SIMPLE_KEPT, SIMPLE_OPEN_BIN, SIMPLE_OTHER, SIMPLE_SIMILAR } from "@/testids";
import { Glyph, Heading, NoteLine, TopBar } from "./parts";
import { UnreadableLine } from "./UnreadableLine";
import { useSimpleText } from "./useSimpleText";

const REASONS: Record<Reason, TextKey> = {
  staying_file_gone: "not_1",
  file_changed: "not_2",
  already_gone: "not_3",
  not_allowed: "not_4",
  stopped: "not_5",
  decided: "not_7",
  no_record: "not_8",
  away: "not_9",
  no_room: "not_10",
  interrupted: "not_11",
  no_bin: "not_12",
  no_bin_here: "not_16",
  room_unknown: "not_13",
  too_large: "not_14",
  place_changed: "not_15",
};

/** There is nothing to go on with after an older version. */
const OLDER_REASONS: Record<Reason, TextKey> = { ...REASONS, away: "old_away", no_room: "old_no_room" };

export function LeftBox({ result, last }: { result: Overview; last: Cleared }) {
  const { say, drive } = useSimpleText();
  const ask = useSimple((s) => s.ask);
  const again = useMemo(() => totalsOf(result).files, [result]);
  const rows = [
    ...Object.entries(last.left).map(([reason, files]) => ({
      files: files ?? 0,
      text: say((result.is_older ? OLDER_REASONS : REASONS)[reason as Reason]),
    })),
    ...Object.entries(last.left_drives).map(([name, files]) => ({
      files,
      text: say("not_6", { name: drive(name) }),
    })),
    ...Object.entries(last.missed_drives ?? {}).map(([name, files]) => ({
      files,
      text: say("not_17", { name: drive(name) }),
    })),
  ].sort((a, b) => b.files - a.files);
  if (rows.length === 0) return null;
  const { stopped = 0, no_room = 0, room_unknown = 0, no_bin = 0, interrupted = 0 } = last.left;
  const hasRest =
    stopped + no_room + room_unknown + no_bin + interrupted > 0 || Object.keys(last.left_drives).length > 0;
  return (
    <section className="bx" style={{ padding: "18px 24px" }}>
      <div className="flex items-center gap-3" style={{ marginBottom: 10 }}>
        <h2 className="sp" style={{ fontSize: 18, lineHeight: "26px", fontWeight: 700 }}>
          {say("not_h", { n: rows.reduce((sum, row) => sum + row.files, 0) })}
        </h2>
        {again > 0 && (
          <button type="button" className="bt" data-testid={SIMPLE_GO_ON} onClick={() => ask(true)}>
            {say(hasRest ? "not_on" : "not_again", { n: again })}
          </button>
        )}
      </div>
      {rows.map((row) => (
        <div key={row.text} className="why">
          <b>{count(row.files)}</b>
          <span className="sp">{row.text}</span>
        </div>
      ))}
    </section>
  );
}

/** Where the files are now. Only the Recycle Bin of this computer still needs a step. */
function SpaceBox({ last }: { last: Cleared }) {
  const { say, drive } = useSimpleText();
  const places = Object.entries(last.places).filter(([, place]) => place.bytes > 0);
  if (places.length === 0) return null;
  const inBin = bytesInBins(last);
  const others = places.filter(([, place]) => place.kind !== "bin");
  const lines = others.map(([name, place]) => (
    <p key={name}>
      {say(place.kind === "nas_bin" ? "done_nas" : "done_gone", { name: drive(name), size: size(place.bytes) })}
    </p>
  ));
  const isFree = others.every(([, place]) => place.kind === "gone");
  return (
    <section className="bx light flex gap-4" style={{ padding: "20px 24px" }}>
      <Glyph name="bin" size={28} />
      <div className="sp flex flex-col" style={{ gap: 10 }}>
        {(inBin > 0 || isFree) && (
          <h2 style={{ fontSize: 18, lineHeight: "26px", fontWeight: 700 }}>
            {say(inBin > 0 ? "done_bin_h" : "done_gone_h")}
          </h2>
        )}
        {inBin > 0 && <p className="lead">{say("done_bin_p", { size: size(inBin) })}</p>}
        {lines}
        {inBin > 0 && (
          <div style={{ marginTop: 4 }}>
            <button
              type="button"
              className="bt pri"
              data-testid={SIMPLE_OPEN_BIN}
              onClick={() => void openRecycleBin().catch(() => undefined)}
            >
              {say("done_bin_btn")}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}

export function DoneStep({ result, last }: { result: Overview; last: Cleared }) {
  const { say } = useSimpleText();
  const toAll = useSimple((s) => s.toAll);
  const otherPlaces = useSimple((s) => s.otherPlaces);
  const lookAt = useSimple((s) => s.lookAt);
  const kept = useMemo(() => totalsOf(result).kept, [result]);
  const isShort = [last.left, last.left_drives, last.missed_drives ?? {}].some((files) => Object.keys(files).length > 0);
  return (
    <>
      <main className="main">
        <div className="col nar" style={{ gap: isShort ? 20 : 28, paddingTop: isShort ? 20 : 48 }}>
          <NoteLine />
          <div className="flex items-start gap-4">
            <span className="round">
              <Glyph name="tick" size={22} />
            </span>
            <div>
              <Heading className="hero small">{say(doneHeading(last), { n: last.files })}</Heading>
              {last.files > 0 && <p className="lead">{say("done_p", { size: size(last.bytes) })}</p>}
            </div>
          </div>
          {last.past_bin && (
            <p role="alert" className="bx light [overflow-wrap:anywhere]" style={{ padding: "18px 24px" }}>
              {say("run_past_bin", { path: last.past_bin })}
            </p>
          )}
          <LeftBox result={result} last={last} />
          <SpaceBox last={last} />
          <section className="flex flex-col gap-2">
            <h2 className="h2">{say("done_next")}</h2>
            <div className="bx nx">
              {result.alike > 0 && (
                <button type="button" data-testid={SIMPLE_SIMILAR} onClick={() => void toAll({ similar: true })}>
                  <Glyph name="photos" size={22} />
                  <span className="sp">
                    <b className="block text-[15px]">{say("done_sim", { n: result.alike })}</b>
                    <span className="dim text-[13px]">{say("done_sim_d")}</span>
                  </span>
                  <Glyph name="right" />
                </button>
              )}
              {kept > 0 && (
                <button type="button" data-testid={SIMPLE_KEPT} onClick={() => lookAt("kept")}>
                  <Glyph name="eye" size={22} />
                  <span className="sp">
                    <b className="block text-[15px]">{say("kept_see")}</b>
                    <span className="dim text-[13px]">{say("see_keep_p", { n: kept })}</span>
                  </span>
                  <Glyph name="right" />
                </button>
              )}
              <button type="button" data-testid={SIMPLE_OTHER} onClick={otherPlaces}>
                <Glyph name="folder" size={22} />
                <span className="sp">
                  <b className="block text-[15px]">{say("done_other")}</b>
                  <span className="dim text-[13px]">{say("done_other_d")}</span>
                </span>
                <Glyph name="right" />
              </button>
            </div>
          </section>
          <UnreadableLine result={result} />
        </div>
      </main>
      <TopBar />
    </>
  );
}
