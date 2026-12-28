// Step 4: the files that would go, each beside the one that stays.

import { useEffect, useMemo, useRef, useState } from "react";

import type { TextKey } from "@/lib/simple/english";
import { size, splitPath } from "@/lib/simple/format";
import { examplesOf, KIND_TEXTS, ofKind, PAGE } from "@/lib/simple/looking";
import { filesOf, totalsOf } from "@/lib/simple/numbers";
import { KINDS, type Overview, type Pair, type PhotoFile } from "@/lib/simple/types";
import { useSimple, type Tab } from "@/store/simple";
import {
  SIMPLE_BACK,
  SIMPLE_CLEAR,
  SIMPLE_KEEP,
  SIMPLE_NEXT,
  SIMPLE_PAIR,
  SIMPLE_PREVIOUS,
  SIMPLE_SUM,
  SIMPLE_TAB,
} from "@/testids";
import { LargeView } from "./LargeView";
import { Band, Glyph, Heading, NoteLine, TopBar } from "./parts";
import { PairPicture, SMALL, useReadAhead } from "./Pictures";
import { useReason, useSimpleText } from "./useSimpleText";

const NAME_END = 9;

function Facts({ file }: { file: PhotoFile }) {
  const { say } = useSimpleText();
  const { folder, name } = splitPath(file.path);
  const pixels = file.width && file.height ? `${file.width}×${file.height} · ` : "";
  return (
    <div className="ft">
      <div className="nm middle" title={name}>
        <span>{name.slice(0, -NAME_END)}</span>
        <span>{name.slice(-NAME_END)}</span>
      </div>
      <div className="mono el front" title={folder}>
        <bdi>{folder}</bdi>
      </div>
      <div className="mono el">
        {pixels}
        {size(file.bytes)}
      </div>
      <div className="mono el">{file.date ?? say("see_nodate")}</div>
    </div>
  );
}

interface PairCardProps {
  pair: Pair;
  onEnlarge(): void;
}

function PairCard({ pair, onEnlarge }: PairCardProps) {
  const { say } = useSimpleText();
  const reason = useReason();
  const keepToo = useSimple((s) => s.keepToo);
  return (
    <article className="pr" data-testid={SIMPLE_PAIR} data-path={pair.copy.path} data-kept={pair.kept}>
      <div className="pp">
        {[pair.stays, pair.copy].map((file, at) => {
          const label = say("see_large", { name: splitPath(file.path).name });
          return (
            <button key={at} type="button" aria-label={label} title={label} onClick={onEnlarge}>
              <PairPicture file={file} />
              {file.video && <span className="tag v">▶</span>}
            </button>
          );
        })}
      </div>
      <div className="bns">
        <Band pair={pair} side="stays" />
        <Band pair={pair} side="copy" />
      </div>
      <div className="fts">
        <Facts file={pair.stays} />
        <Facts file={pair.copy} />
      </div>
      <div className="act">
        <span className="sp">{reason(pair)}</span>
        <button
          type="button"
          className="bt"
          data-testid={SIMPLE_KEEP}
          aria-pressed={pair.kept}
          onClick={() => void keepToo(pair, !pair.kept)}
        >
          {say(pair.kept ? "see_btn2" : "see_btn")}
        </button>
      </div>
    </article>
  );
}

/** The files of a tab, as they are when it opens: a pair that is kept stays in its place.
 * Only the examples begin before all pairs are here; elsewhere the others would push in between. */
function pathsOf(tab: Tab, result: Overview, keptNow: readonly string[]): string[] {
  const going = result.pairs.filter((pair) => !pair.kept);
  const paths = (pairs: readonly Pair[]) => pairs.map((pair) => pair.copy.path);
  if (tab === "examples") return paths(examplesOf(result));
  if (result.rest !== null) return [];
  if (tab !== "kept") return paths(ofKind(going, tab));
  const kept = paths(result.pairs.filter((pair) => pair.kept));
  return [...kept].sort((a, b) => keptNow.indexOf(b) - keptNow.indexOf(a));
}

export function LookStep({ result }: { result: Overview }) {
  const { say } = useSimpleText();
  const tab = useSimple((s) => s.tab);
  const lookAt = useSimple((s) => s.lookAt);
  const goHome = useSimple((s) => s.goHome);
  const ask = useSimple((s) => s.ask);
  const isAsking = useSimple((s) => s.isAsking);
  const listPath = result.list_path;

  const isWhole = result.rest === null;
  const [order, setOrder] = useState({ tab: null as Tab | null, list: "", paths: [] as string[], isWhole });
  const [page, setPage] = useState(0);
  const [large, setLarge] = useState<number | null>(null);
  const grid = useRef<HTMLDivElement>(null);
  const tabs = useRef<HTMLDivElement>(null);

  if (order.tab !== tab || order.list !== listPath) {
    setOrder({ tab, list: listPath, paths: pathsOf(tab, result, useSimple.getState().keptNow), isWhole });
    setPage(0);
    setLarge(null);
  } else if (isWhole && !order.isWhole) {
    // The other pairs are here: they come after those that the user sees already.
    const paths = new Set([...order.paths, ...pathsOf(tab, result, useSimple.getState().keptNow)]);
    setOrder({ ...order, paths: [...paths], isWhole });
  }

  const totals = useMemo(() => totalsOf(result), [result]);
  const byPath = useMemo(() => new Map(result.pairs.map((pair) => [pair.copy.path, pair])), [result.pairs]);
  const pairsAt = (number: number) =>
    order.paths
      .slice(number * PAGE, (number + 1) * PAGE)
      .map((path) => byPath.get(path))
      .filter((pair) => pair !== undefined);
  const pairs = pairsAt(page);
  const pages = Math.ceil(order.paths.length / PAGE);
  const filesAt = (number: number) => (number < 0 ? [] : pairsAt(number).flatMap((pair) => [pair.stays, pair.copy]));
  useReadAhead(filesAt(page), [...filesAt(page + 1), ...filesAt(page - 1)], SMALL);

  const pictureAt = (at: number) => grid.current?.querySelectorAll<HTMLElement>(".pp > button")[at];
  const turned = useRef(false);
  useEffect(() => {
    if (!turned.current) return;
    turned.current = false;
    grid.current?.scrollTo?.({ top: 0 });
    pictureAt(0)?.focus();
  }, [page]);
  const turn = (by: number) => {
    turned.current = true;
    setPage(page + by);
  };

  const isPlain = large === null && !isAsking;
  useEffect(() => {
    if (!isPlain) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      goHome();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [isPlain, goHome]);

  const shownTabs: { tab: Tab; name: TextKey; files: number | null }[] = [
    { tab: "examples", name: "see_mix", files: null },
    ...KINDS.map((kind) => ({ tab: kind, name: KIND_TEXTS[kind].name, files: totals.kinds[kind].files })).filter(
      (one) => one.files > 0 || one.tab === tab
    ),
    { tab: "kept", name: "see_keep", files: totals.kept },
  ];
  const moveTab = (by: number) => {
    const at = shownTabs.findIndex((one) => one.tab === tab);
    lookAt(shownTabs[(at + by + shownTabs.length) % shownTabs.length].tab);
    requestAnimationFrame(() =>
      tabs.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus()
    );
  };

  const filesBefore = (upTo: number) =>
    order.paths.slice(0, upTo).reduce((sum, path) => {
      const pair = byPath.get(path);
      return sum + (pair === undefined ? 0 : filesOf(pair));
    }, 0);
  const line = () => {
    if (tab === "examples") return say("see_mix_p");
    if (tab === "kept") {
      return totals.kept === 0 ? say("see_keep_0") : say("see_keep_p", { n: totals.kept });
    }
    if (!isWhole) return say("wait");
    return say("see_kind_p", {
      a: filesBefore(page * PAGE) + 1,
      b: filesBefore((page + 1) * PAGE),
      n: filesBefore(order.paths.length),
    });
  };

  return (
    <>
      <TopBar
        left={
          <>
            <button type="button" className="bt sm" data-testid={SIMPLE_BACK} onClick={goHome}>
              <Glyph name="left" />
              {say("see_back")}
            </button>
            <Heading className="">{say("see_h")}</Heading>
          </>
        }
      />
      <main className="look">
        <NoteLine />
        <div className="flex flex-wrap items-center" style={{ gap: "8px 16px" }}>
          <div
            ref={tabs}
            className="tabs"
            role="tablist"
            onKeyDown={(event) => {
              if (event.key === "ArrowRight") moveTab(1);
              if (event.key === "ArrowLeft") moveTab(-1);
            }}
          >
            {shownTabs.map((one) => (
              <button
                key={one.tab}
                type="button"
                role="tab"
                className="tab"
                aria-selected={one.tab === tab}
                tabIndex={one.tab === tab ? 0 : -1}
                data-testid={SIMPLE_TAB}
                data-tab={one.tab}
                onClick={() => lookAt(one.tab)}
              >
                {say(one.name)}
                {one.files !== null && <span className="dim"> {one.files.toLocaleString("en-US")}</span>}
              </button>
            ))}
          </div>
          <p className="dim" style={{ fontSize: 13 }}>
            {line()}
          </p>
        </div>
        <div ref={grid} className="prs" role="tabpanel">
          {pairs.map((pair, at) => (
            <PairCard key={pair.copy.path} pair={pair} onEnlarge={() => setLarge(at)} />
          ))}
        </div>
      </main>
      <footer className="bar">
        <button
          type="button"
          className="bt"
          data-testid={SIMPLE_PREVIOUS}
          disabled={page === 0}
          onClick={() => turn(-1)}
        >
          <Glyph name="left" />
          {say("see_prev")}
        </button>
        <button
          type="button"
          className="bt"
          data-testid={SIMPLE_NEXT}
          disabled={page >= pages - 1}
          onClick={() => turn(1)}
        >
          {tab === "examples" && <Glyph name="again" />}
          {say(tab === "examples" ? "see_more" : "see_next")}
          {tab !== "examples" && <Glyph name="right" />}
        </button>
        <span className="sp" />
        <b className="hide2" data-testid={SIMPLE_SUM}>
          {say("see_sum", { n: totals.files, size: size(totals.bytes) })}
        </b>
        <button
          type="button"
          className="bt pri"
          style={{ marginLeft: 8 }}
          data-testid={SIMPLE_CLEAR}
          disabled={totals.files === 0}
          onClick={() => ask(true)}
        >
          {say("found_go", { n: totals.files })}
        </button>
      </footer>
      {large !== null && pairs[large] !== undefined && (
        <LargeView
          pairs={pairs}
          at={large}
          onMove={setLarge}
          onClose={() => {
            setLarge(null);
            // After the page of pairs can take the focus again.
            requestAnimationFrame(() => pictureAt(large * 2)?.focus());
          }}
        />
      )}
    </>
  );
}
