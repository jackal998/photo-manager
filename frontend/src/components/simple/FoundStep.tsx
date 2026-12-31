// Step 3: what was found, or that there is nothing to clear.

import { useMemo } from "react";

import { size } from "@/lib/simple/format";
import { examplesOf, KIND_TEXTS } from "@/lib/simple/looking";
import { totalsOf } from "@/lib/simple/numbers";
import { KINDS, type Overview, type PhotoFile } from "@/lib/simple/types";
import { useSimple } from "@/store/simple";
import { SIMPLE_AGAIN, SIMPLE_CLEAR, SIMPLE_KEPT, SIMPLE_KIND, SIMPLE_OTHER, SIMPLE_SEE } from "@/testids";
import { Glyph, Heading, NoteLine, Sure, TopBar } from "./parts";
import { PairPicture } from "./Pictures";
import { UnreadableLine } from "./UnreadableLine";
import { useSimpleText } from "./useSimpleText";

function StayBox({ result }: { result: Overview }) {
  const { say } = useSimpleText();
  const rows = [
    { files: result.alike, name: "stay_sim", about: "stay_sim_d" },
    { files: result.not_proven, name: "stay_seem", about: "stay_seem_d" },
    { files: result.too_large ?? 0, name: "stay_large", about: "stay_large_d" },
    { files: result.unsure, name: "stay_not", about: "stay_not_d" },
  ] as const;
  const shown = rows.filter((row) => row.files > 0);
  if (shown.length === 0) return null;
  return (
    <aside className="bx stay">
      <h2>
        <Glyph name="tick" size={16} />
        {say("stay_h")}
      </h2>
      {shown.map(({ files, name, about }) => (
        <div key={name}>
          <div className="n">{say(name, { n: files })}</div>
          <div className="d">{say(about)}</div>
        </div>
      ))}
    </aside>
  );
}

function SourceLine({ result, hasOther }: { result: Overview; hasOther: boolean }) {
  const { say, searched, at } = useSimpleText();
  const startSearch = useSimple((s) => s.startSearch);
  const otherPlaces = useSimple((s) => s.otherPlaces);
  const { folders, at: when } = result.scanned;
  return (
    <div className="top-lines">
      <div className="src">
        <span className="dim el">
          {say("found_src", { n: result.looked_at, places: searched(folders), date: at(when) })}
        </span>
        <button type="button" className="bt sm" data-testid={SIMPLE_AGAIN} onClick={() => void startSearch(folders)}>
          <Glyph name="again" />
          {say("found_again")}
        </button>
        {hasOther && (
          <button type="button" className="bt sm" data-testid={SIMPLE_OTHER} onClick={otherPlaces}>
            <Glyph name="folder" size={16} />
            {say("found_other")}
          </button>
        )}
      </div>
      <UnreadableLine result={result} />
    </div>
  );
}

function Sample({ file, isGoing }: { file: PhotoFile; isGoing: boolean }) {
  const { say } = useSimpleText();
  return (
    <span>
      <PairPicture file={file} />
      <span className={isGoing ? "tag d" : "tag k"}>
        <Glyph name={isGoing ? "go" : "tick"} size={12} />
        {say(isGoing ? "see_go" : "see_stay")}
      </span>
    </span>
  );
}

export function FoundStep({ result }: { result: Overview }) {
  const { say } = useSimpleText();
  const ask = useSimple((s) => s.ask);
  const lookAt = useSimple((s) => s.lookAt);
  const totals = useMemo(() => totalsOf(result), [result]);
  const order = useMemo(() => examplesOf(result), [result]);

  // The DOM order is the order of Tab: the main button is reached first.
  return (
    <>
      <main className="main">
        <div className="col">
          <NoteLine />
          <div className="two">
            <div className="flex flex-col" style={{ gap: 14 }}>
              <div>
                <Heading className="hero">{say("found_h", { size: size(totals.bytes) })}</Heading>
                <p style={{ fontSize: 18, lineHeight: "26px", marginTop: 2 }}>
                  {totals.videos > 0
                    ? say("found_p", { n: totals.files, v: totals.videos })
                    : say("found_p0", { n: totals.files })}
                </p>
              </div>
              <div className="lead flex flex-wrap" style={{ gap: "4px 24px" }}>
                <Sure>{say("found_a1")}</Sure>
                {result.deleted === 0 && <Sure>{say("found_a2")}</Sure>}
              </div>
              <div className="flex flex-col" style={{ gap: 6 }}>
                <div className="split" aria-hidden="true">
                  <span className="a" style={{ flex: `${totals.stay} 1 0` }} />
                  <span className="b" style={{ flex: `${totals.files} 1 0` }} />
                </div>
                <div className="lg">
                  <span>
                    <span className="key a" />
                    {say("found_bar1", { n: totals.stay })}
                    {totals.kept > 0 && say("list_sep") + say("found_kept", { n: totals.kept })}
                  </span>
                  <span>
                    <span className="key b" />
                    {say("found_bar2", { n: totals.files })}
                  </span>
                </div>
              </div>
              <div className="flex flex-wrap" style={{ gap: 12, marginTop: 6 }}>
                <button type="button" className="bt big pri" data-testid={SIMPLE_CLEAR} onClick={() => ask(true)}>
                  {say("found_go", { n: totals.files })}
                </button>
                <button type="button" className="bt big" data-testid={SIMPLE_SEE} onClick={() => lookAt("examples")}>
                  <Glyph name="eye" size={16} />
                  {say("found_see")}
                </button>
              </div>
              {result.other_marks > 0 && (
                <p className="dim">{say("found_other_marks", { n: result.other_marks })}</p>
              )}
            </div>
            <StayBox result={result} />
          </div>
          <section className="flex flex-col" style={{ gap: 10 }}>
            <h2 className="h2">{say("kind_h")}</h2>
            <div className="kds">
              {KINDS.map((kind) => {
                const sample = order.find((pair) => pair.why === kind);
                if (sample === undefined) return null;
                const { name, about } = KIND_TEXTS[kind];
                const { files, bytes } = totals.kinds[kind];
                return (
                  <button
                    key={kind}
                    type="button"
                    className="kd"
                    data-testid={SIMPLE_KIND}
                    data-kind={kind}
                    onClick={() => lookAt(kind)}
                  >
                    <span className="ps">
                      <Sample file={sample.stays} isGoing={false} />
                      <Sample file={sample.copy} isGoing />
                    </span>
                    <span className="bd">
                      <span className="nm">
                        <b>{say(name)}</b>
                        <span className="sp" />
                        <span className="see">
                          {say("kind_see")}
                          <Glyph name="right" size={12} />
                        </span>
                      </span>
                      <span className="font-semibold">{say("kind_n", { n: files, size: size(bytes) })}</span>
                      <span className="dim" style={{ fontSize: 13 }}>
                        {say(about)}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          </section>
          <SourceLine result={result} hasOther />
        </div>
      </main>
      <TopBar />
    </>
  );
}

export function NothingStep({ result }: { result: Overview }) {
  const { say } = useSimpleText();
  const otherPlaces = useSimple((s) => s.otherPlaces);
  const lookAt = useSimple((s) => s.lookAt);
  const { kept } = useMemo(() => totalsOf(result), [result]);
  const tooLarge = result.too_large ?? 0;
  const why = tooLarge > 0 ? say("none_large", { n: tooLarge }) : say("none_p", { n: result.looked_at });
  return (
    <>
      <main className="main">
        <div className="col" style={{ gap: 56 }}>
          <NoteLine />
          <div className="two">
            <div className="flex flex-col" style={{ gap: 28 }}>
              <div className="flex items-start gap-4">
                <span className="round">
                  <Glyph name="tick" size={22} />
                </span>
                <div>
                  <Heading className="hero small">{say("none_h")}</Heading>
                  <p className="lead">
                    {kept > 0 ? say("see_keep_p", { n: kept }) : why}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap" style={{ paddingLeft: 60, gap: 12 }}>
                <button type="button" className="bt big pri" data-testid={SIMPLE_OTHER} onClick={otherPlaces}>
                  <Glyph name="folder" size={18} />
                  {say("found_other")}
                </button>
                {kept > 0 && (
                  <button type="button" className="bt big" data-testid={SIMPLE_KEPT} onClick={() => lookAt("kept")}>
                    <Glyph name="eye" size={16} />
                    {say("kept_see")}
                  </button>
                )}
              </div>
            </div>
            <StayBox result={result} />
          </div>
          <SourceLine result={result} hasOther={false} />
        </div>
      </main>
      <TopBar />
    </>
  );
}
