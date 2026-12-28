// In place of the result, when an older version of the app found it: it needs one new search.

import { size } from "@/lib/simple/format";
import { doneHeading } from "@/lib/simple/looking";
import type { Overview } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_AGAIN, SIMPLE_OTHER } from "@/testids";
import { LeftBox, SpaceBox } from "./DoneStep";
import { Glyph, Heading, NoteLine, TopBar } from "./parts";
import { useSimpleText } from "./useSimpleText";

export function OlderStep({ result }: { result: Overview }) {
  const { say, searched, at } = useSimpleText();
  const startSearch = useSimple((s) => s.startSearch);
  const otherPlaces = useSimple((s) => s.otherPlaces);
  const { last, looked_at, scanned } = result;
  const { folders, at: when } = scanned;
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
              <p className="dim">
                {say("found_src", { n: looked_at, places: searched(folders), date: at(when) })}
              </p>
              <div className="flex flex-wrap" style={{ gap: 12, marginTop: 12 }}>
                <button
                  type="button"
                  className="bt big pri"
                  data-testid={SIMPLE_AGAIN}
                  onClick={() => void startSearch(folders)}
                >
                  {say("old_go")}
                </button>
                <button type="button" className="bt big" data-testid={SIMPLE_OTHER} onClick={otherPlaces}>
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
                {last.files > 0 && <p>{say("done_p", { size: size(last.bytes) })}</p>}
              </div>
              <LeftBox result={result} last={last} />
              <SpaceBox last={last} />
            </section>
          )}
        </div>
      </main>
      <TopBar />
    </>
  );
}
