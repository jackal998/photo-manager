// The drives without a bin where the user agreed that files are gone for good. The numbers can
// change while the question is open, so a tick holds only for the ones it was given for.

import { useCallback, useState } from "react";

import type { Question, Row } from "@/lib/simple/question";

const NONE: ReadonlyMap<string, string> = new Map();
const numbersOf = (row: Row) => `${row.files} ${row.bytes}`;

export function useTicks(question: Question | null) {
  const [ticks, setTicks] = useState(NONE);
  const now = new Map(question?.gone.map((row) => [row.drives[0], numbersOf(row)]));
  const held = [...ticks].filter(([drive, numbers]) => now.get(drive) === numbers);
  if (held.length < ticks.size) setTicks(new Map(held));
  return {
    ticked: new Set(held.map(([drive]) => drive)) as ReadonlySet<string>,
    onTick: (drives: ReadonlySet<string>) =>
      setTicks(new Map([...drives].map((drive) => [drive, now.get(drive) ?? ""]))),
    forget: useCallback(() => setTicks(NONE), []),
  };
}
