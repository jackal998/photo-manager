// Every key of the view. Opens by itself the first time, and with "?". The box is also
// the one of "Decide many at once", with its own keys.

import type { ReactNode } from "react";

import type { TextKey } from "@/lib/decide/english";
import { useDecideKeysPanel } from "@/store/decideKeysPanel";
import { DECIDE_KEYS_PANEL, DECIDE_KEYS_START } from "@/testids";
import { Keycap } from "./parts";
import { useDecideText } from "./useDecideText";

type Row = readonly [caps: readonly string[], text: TextKey];

export interface Section {
  heading: TextKey;
  rows: readonly Row[];
}

const LEFT: readonly Section[] = [
  {
    heading: "keys.heading_decide",
    rows: [
      [["Enter"], "keys.enter"],
      [["A"], "keys.keep_all"],
      [["U"], "keys.undo"],
    ],
  },
  {
    heading: "keys.heading_change",
    rows: [
      [["1", "~–", "9"], "keys.toggle"],
      [["Shift", "1", "~–", "9"], "keys.keep_only"],
      [["↑ ↓ ← →"], "keys.arrows"],
      [["D"], "keys.delete"],
      [["K"], "keys.keep"],
    ],
  },
];

const RIGHT: readonly Section[] = [
  {
    heading: "keys.heading_closer",
    rows: [
      [["C"], "keys.close_up"],
      [["−", "+"], "keys.zoom"],
      [["Shift", "↑ ↓ ← →"], "keys.move"],
    ],
  },
  {
    heading: "keys.heading_around",
    rows: [
      [["N"], "keys.next"],
      [["P"], "keys.previous"],
      [["Esc"], "keys.esc"],
    ],
  },
];

/** "~" in front: a sign between two keys, not a key. */
function Caps({ caps }: { caps: readonly string[] }) {
  return caps.map((cap, at) =>
    cap.startsWith("~") ? (
      <span key={at} className="text-ink-muted">
        {cap.slice(1)}
      </span>
    ) : (
      <Keycap key={at}>{cap}</Keycap>
    )
  );
}

function Column({ sections }: { sections: readonly Section[] }) {
  const { say } = useDecideText();
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-5">
      {sections.map(({ heading, rows }) => (
        <section key={heading}>
          <h2 className="mb-1 text-[13px] font-bold text-ink-muted">{say(heading)}</h2>
          <dl className="flex flex-col gap-0.5">
            {rows.map(([caps, words]) => (
              <div key={words} className="flex min-h-8 items-center gap-3">
                <dt className="flex w-[148px] flex-shrink-0 items-center gap-1">
                  <Caps caps={caps} />
                </dt>
                <dd className="text-[13px] leading-[18px]">{say(words)}</dd>
              </div>
            ))}
          </dl>
        </section>
      ))}
    </div>
  );
}

/** `?` in a text is drawn as the key. */
function withKeys(words: string): ReactNode[] {
  return words
    .split("`")
    .map((part, at) => (at % 2 === 1 ? <Keycap key={at}>{part}</Keycap> : part));
}

interface KeysBoxProps {
  title: TextKey;
  intro: TextKey;
  columns: readonly (readonly Section[])[];
  foot?: ReactNode;
  close: TextKey;
  onClose: () => void;
}

export function KeysBox({ title, intro, columns, foot, close, onClose }: KeysBoxProps) {
  const { say } = useDecideText();
  return (
    <div className="absolute inset-0 z-10 flex items-center justify-center overflow-y-auto bg-image-surround/55">
      <div
        role="group"
        aria-label={say(title)}
        data-testid={DECIDE_KEYS_PANEL}
        className="flex w-[960px] max-w-[calc(100%-32px)] flex-col gap-5 rounded-[14px] bg-toolbar px-8 pb-6 pt-7 shadow-[0_12px_40px_rgba(36,33,30,0.35)]"
      >
        <div className="flex flex-col gap-1.5">
          <h1 className="text-[22px] font-bold leading-7">{say(title)}</h1>
          <p className="text-[14px] leading-5">{say(intro)}</p>
        </div>
        <div className="flex gap-8">
          {columns.map((sections, at) => (
            <Column key={at} sections={sections} />
          ))}
        </div>
        <div className="flex items-center justify-between gap-4 border-t border-group-line pt-4 text-[13px] text-ink-muted">
          <span className="flex items-center gap-1.5">{foot}</span>
          <button
            type="button"
            data-testid={DECIDE_KEYS_START}
            onClick={onClose}
            className="inline-flex h-11 items-center gap-2 rounded-[8px] border border-warm bg-warm pl-3 pr-4 text-[14px] font-semibold text-white hover:bg-warm-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-warm focus-visible:ring-offset-2"
          >
            <Keycap>Enter</Keycap>
            {say(close)}
          </button>
        </div>
      </div>
    </div>
  );
}

const COLUMNS = [LEFT, RIGHT];

export function KeysPanel() {
  const { say } = useDecideText();
  const state = useDecideKeysPanel((s) => s.state);
  const hide = useDecideKeysPanel((s) => s.hide);
  if (state !== "first" && state !== "open") return null;
  return (
    <KeysBox
      title="keys.title"
      intro="keys.intro"
      columns={COLUMNS}
      foot={withKeys(say("keys.foot"))}
      close={state === "first" ? "keys.start" : "keys.close"}
      onClose={hide}
    />
  );
}
