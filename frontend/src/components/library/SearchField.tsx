// Where a clue is typed. After some rounds, other words can be another topic, or take the place of the old ones.

import { useEffect, useState } from "react";

import { useSearch } from "@/store/search";
import { SEARCH_EXAMPLE, SEARCH_FIELD, SEARCH_GO, SEARCH_KEEP } from "@/testids";
import { useLibraryText } from "./useLibraryText";

const LONGEST = 300;
// The photos in view come first.
const GET_READY_AFTER_MS = 3000;

export function Lens() {
  return (
    <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
      <circle cx="8.5" cy="8.5" r="5.5" />
      <path d="M12.8 12.8 17 17" />
    </svg>
  );
}

/** ``text``: what is looked for now. */
export function SearchField({ text = "" }: { text?: string }) {
  const { t } = useLibraryText();
  const [typed, setTyped] = useState(text);
  // One step back, and other words, also show in the field. It stays the same one, so the focus stays in it.
  const [shown, setShown] = useState(text);
  if (shown !== text) {
    setShown(text);
    setTyped(text);
  }
  const { begin, step, prepare } = useSearch.getState();
  // Reading everything takes some seconds: who begins to type finds it done.
  useEffect(() => {
    const timer = window.setTimeout(prepare, GET_READY_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [prepare]);
  const hasMore = useSearch(
    (s) => s.changes.size + (s.clue?.right.length ?? 0) + (s.clue?.wrong.length ?? 0) + (s.clue?.more.length ?? 0) > 0
  );
  const wanted = typed.trim();
  const isOther = hasMore && wanted !== "" && wanted !== text;
  return (
    <form
      className="find"
      role="search"
      onSubmit={(event) => {
        event.preventDefault();
        if (wanted === "") return;
        if (wanted === text) step();
        else begin(wanted);
      }}
    >
      <label>
        <Lens />
        <input
          type="text"
          value={typed}
          maxLength={LONGEST}
          autoComplete="off"
          aria-label={t("web.search.what", "What are you looking for?")}
          placeholder={t("web.search.hint", "Type whatever comes to mind. Vague is fine.")}
          data-testid={SEARCH_FIELD}
          onFocus={prepare}
          onChange={(event) => setTyped(event.target.value)}
        />
      </label>
      <button type="submit" className="bt pri" data-testid={SEARCH_GO} disabled={wanted === ""}>
        {isOther ? t("web.search.anew", "Find as a new topic") : t("web.search.go", "Find")}
      </button>
      {isOther && (
        <button type="button" className="bt" data-testid={SEARCH_KEEP} onClick={() => step(() => ({ text: wanted }))}>
          {t("web.search.keep", "Use these words, keep the rest")}
        </button>
      )}
    </form>
  );
}

export function Examples() {
  const { t } = useLibraryText();
  const { begin } = useSearch.getState();
  const examples = [
    t("web.search.example_1", "experiment"),
    t("web.search.example_2", "scenery in Japan"),
    t("web.search.example_3", "recent dinners"),
    t("web.search.example_4", "a red motorbike"),
    t("web.search.example_5", "I only remember a waterfall"),
  ];
  return (
    <div className="examples">
      <span>{t("web.search.examples", "For example")}</span>
      {examples.map((text) => (
        <button key={text} type="button" className="pill" data-testid={SEARCH_EXAMPLE} onClick={() => begin(text)}>
          {text}
        </button>
      ))}
    </div>
  );
}
