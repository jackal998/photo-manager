// One line about the files that the scan could not read, and which ones when it is pressed.
// They are only shown: nothing here can choose or delete one.

import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useRef, useState } from "react";

import { getUnreadable } from "@/api/client";
import type { TextKey } from "@/lib/simple/english";
import { splitPath } from "@/lib/simple/format";
import type { Overview, Unreadable } from "@/lib/simple/types";
import { SIMPLE_UNREADABLE, SIMPLE_UNREADABLE_CLOSE, SIMPLE_UNREADABLE_LIST } from "@/testids";
import { Glyph } from "./parts";
import { SimpleDialog } from "./SimpleDialog";
import { useSimpleText } from "./useSimpleText";

const WHY: Record<Unreadable["why"], TextKey> = { damaged: "bad_r1", not_read: "bad_r2" };
const ROW = 56; // as in simple.css

/** Thousands are possible, so only the rows in sight are drawn. */
function Names({ files }: { files: readonly Unreadable[] }) {
  const { say } = useSimpleText();
  const box = useRef<HTMLDivElement>(null);
  const rows = useVirtualizer({
    count: files.length,
    getScrollElement: () => box.current,
    estimateSize: () => ROW,
    overscan: 6,
    initialRect: { width: 584, height: 392 },
  });
  return (
    <div
      ref={box}
      className="names"
      role="group"
      aria-label={say("bad_h", { n: files.length })}
      tabIndex={0}
      data-testid={SIMPLE_UNREADABLE_LIST}
    >
      <ul style={{ position: "relative", height: rows.getTotalSize() }}>
        {rows.getVirtualItems().map(({ index, start }) => {
          const { path, why } = files[index];
          const { folder, name } = splitPath(path);
          return (
            <li
              key={path}
              className="one"
              title={path}
              aria-setsize={files.length}
              aria-posinset={index + 1}
              style={{ transform: `translateY(${start}px)` }}
            >
              <b>{name}</b>
              <span className="dim">{say(WHY[why])}</span>
              <span className="at">{folder}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** The names are only read now, as the page does not need them. Each search has its own. */
function NamesOf({ listPath }: { listPath: string }) {
  const { say } = useSimpleText();
  const [files, setFiles] = useState<Unreadable[] | "failed" | null>(null);
  useEffect(() => {
    let isOpen = true;
    getUnreadable(listPath)
      .catch(() => "failed" as const)
      .then((found) => isOpen && setFiles(found));
    return () => {
      isOpen = false;
    };
  }, [listPath]);
  if (files === null || files === "failed") {
    return <p role="status">{say(files === null ? "wait" : "bad_failed")}</p>;
  }
  return <Names files={files} />;
}

export function UnreadableLine({ result }: { result: Overview }) {
  const { say } = useSimpleText();
  const [isOpen, setIsOpen] = useState(false);
  const n = result.unreadable ?? 0;
  if (n === 0) return null;
  const close = () => setIsOpen(false);
  return (
    <>
      <button type="button" className="bad" data-testid={SIMPLE_UNREADABLE} onClick={() => setIsOpen(true)}>
        <Glyph name="info" size={16} />
        <span>{say("bad_n", { n })}</span>
        <span className="see">
          {say("bad_see")}
          <Glyph name="right" size={12} />
        </span>
      </button>
      <SimpleDialog
        isOpen={isOpen}
        onClose={close}
        title={say("bad_h", { n })}
        lead={say("bad_p", { n })}
        buttons={(first) => (
          <button ref={first} type="button" className="bt" data-testid={SIMPLE_UNREADABLE_CLOSE} onClick={close}>
            {say("bad_close")}
          </button>
        )}
      >
        <NamesOf key={result.scanned.at} listPath={result.list_path} />
      </SimpleDialog>
    </>
  );
}
