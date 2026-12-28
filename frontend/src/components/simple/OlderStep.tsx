// In place of the result, when an older version of the app found it: it needs one new search.

import { openRecycleBin } from "@/api/client";
import { size } from "@/lib/simple/format";
import { doneHeading } from "@/lib/simple/looking";
import { bytesInBins } from "@/lib/simple/numbers";
import type { Cleared, Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_AGAIN, SIMPLE_OPEN_BIN, SIMPLE_OTHER } from "@/testids";
import { LeftBox } from "./DoneStep";
import { Glyph, Heading, NoteLine, TopBar } from "./parts";
import { useSimpleText } from "./useSimpleText";

/** Where the files went. They were cleared with less proof, so nothing here says that a copy is left. */
function CheckBox({ last }: { last: Cleared }) {
  const { say, drive } = useSimpleText();
  const places = Object.entries(last.places).filter(([, place]) => place.bytes > 0);
  if (places.length === 0) return null;
  const inBin = bytesInBins(last);
  const canComeBack = places.some(([, place]) => place.kind !== "gone");
  return (
    <section className="bx light flex gap-4" style={{ padding: "20px 24px" }}>
      <Glyph name="bin" size={28} />
      <div className="sp flex flex-col" style={{ gap: 10 }}>
        {canComeBack && (
          <h2 style={{ fontSize: 18, lineHeight: "26px", fontWeight: 700 }}>{say("old_keep_h")}</h2>
        )}
        <p className="lead">{say("old_less")}</p>
        {canComeBack && <p className="lead">{say("old_keep_p")}</p>}
        {inBin > 0 && <p>{say("old_bin", { size: size(inBin) })}</p>}
        {places
          .filter(([, place]) => place.kind !== "bin")
          .map(([name, place]) => (
            <p key={name}>
              {say(place.kind === "nas_bin" ? "old_nas" : "old_gone", { name: drive(name), size: size(place.bytes) })}
            </p>
          ))}
        {inBin > 0 && (
          <div style={{ marginTop: 4 }}>
            <button
              type="button"
              className="bt"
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

export function OlderStep({ result }: { result: Overview }) {
  const { say, searched, at } = useSimpleText();
  const startSearch = useSimple((s) => s.startSearch);
  const otherPlaces = useSimple((s) => s.otherPlaces);
  const { last, looked_at, scanned } = result;
  const { folders, at: when } = scanned;
  const hasPlaces = folders.length > 0;
  return (
    <>
      <main className="main">
        <div className="col nar" style={{ gap: last === null ? 28 : 20, paddingTop: last === null ? 48 : 20 }}>
          <NoteLine />
          <div className="flex items-start gap-4">
            <span className="round">
              <Glyph name="info" size={22} />
            </span>
            <div className="flex flex-col" style={{ gap: 8 }}>
              <Heading className="hero small">{say("old_h")}</Heading>
              <p className="lead">{say("old_p")}</p>
              {hasPlaces && (
                <p className="dim">
                  {say("found_src", { n: looked_at, places: searched(folders), date: at(when) })}
                </p>
              )}
              <div className="flex flex-wrap" style={{ gap: 12, marginTop: 12 }}>
                {hasPlaces && (
                  <button
                    type="button"
                    className="bt big pri"
                    data-testid={SIMPLE_AGAIN}
                    onClick={() => void startSearch(folders)}
                  >
                    {say("old_go")}
                  </button>
                )}
                <button type="button" className={hasPlaces ? "bt big" : "bt big pri"} data-testid={SIMPLE_OTHER} onClick={otherPlaces}>
                  <Glyph name="folder" size={16} />
                  {say("found_other")}
                </button>
              </div>
              <p className="dim">{say("start_time")}</p>
            </div>
          </div>
          {last !== null && (
            <section className="flex flex-col" style={{ gap: 12 }}>
              <div>
                <h2 style={{ fontSize: 18, lineHeight: "26px", fontWeight: 700 }}>
                  {say(doneHeading(last), { n: last.files })}
                </h2>
                {last.files > 0 && <p>{say("old_all", { size: size(last.bytes) })}</p>}
              </div>
              <LeftBox result={result} last={last} />
              <CheckBox last={last} />
            </section>
          )}
        </div>
      </main>
      <TopBar />
    </>
  );
}
