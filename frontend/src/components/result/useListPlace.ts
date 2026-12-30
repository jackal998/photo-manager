// Where the list stands after something else happened: a decided group left it,
// or the view "Decide one by one" has closed. The cursor, the preview and the
// focus go to the group the user would look for.

import { useEffect, useRef, type RefObject } from "react";

import type { Group } from "@/api/types";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";

interface ListPlace {
  scrollRef: RefObject<HTMLDivElement | null>;
  /** The groups of the list, in its order, and those the switches leave in it. */
  allGroups: readonly Group[];
  groups: readonly Group[];
  /** The cursor on the first file row of the group, or on its header when the
   *  group is collapsed. Null: nowhere. */
  goToGroup: (groupNumber: number | null, align: "auto" | "center") => void;
}

/** The group itself when it is still there, or the next one, or the one before. */
function nearest(
  order: readonly number[],
  stays: ReadonlySet<number>,
  groupNumber: number
): number | null {
  const at = order.indexOf(groupNumber);
  return (
    order.slice(Math.max(at, 0)).find((n) => stays.has(n)) ??
    order.slice(0, Math.max(at, 0)).reverse().find((n) => stays.has(n)) ??
    null
  );
}

const numbers = (groups: readonly Group[]) => groups.map((g) => g.group_number);

export function useListPlace({ scrollRef, allGroups, groups, goToGroup }: ListPlace): void {
  const groupDecision = useAppStore((s) => s.groupDecision);
  const returnTo = useDecideView((s) => s.returnTo);
  const listReturned = useDecideView((s) => s.listReturned);
  const shownBefore = useRef<readonly number[]>([]);
  const followed = useRef(groupDecision?.id ?? null);

  useEffect(() => {
    const before = shownBefore.current;
    const shown = numbers(groups);
    shownBefore.current = shown;
    const isNew = groupDecision !== null && groupDecision.id !== followed.current;
    followed.current = groupDecision?.id ?? followed.current;
    const stays = new Set(shown);

    if (returnTo !== null) {
      listReturned();
      scrollRef.current?.focus({ preventScroll: true });
      goToGroup(nearest(numbers(allGroups), stays, returnTo), "center");
      return;
    }
    // A page is decided in a view of its own, and that one says where the list goes.
    if (!isNew || groupDecision.groupNumber === null) return;
    const decided = groupDecision.groupNumber;
    if (!before.includes(decided) || stays.has(decided)) return;
    // The pressed button is gone, or it is the next group's button by now (rows
    // are reused): Space would decide that group unseen. The list takes the focus.
    const focused = document.activeElement;
    if (focused === document.body || scrollRef.current?.contains(focused)) {
      scrollRef.current?.focus({ preventScroll: true });
    }
    goToGroup(nearest(before, stays, decided), "auto");
  }, [allGroups, groups, groupDecision, returnTo, listReturned, goToGroup, scrollRef]);
}
