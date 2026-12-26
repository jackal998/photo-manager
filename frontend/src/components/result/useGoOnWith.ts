// The buttons of the empty list: group in another way, and stand on the first group of it.
import { useCallback, useLayoutEffect, useState, type RefObject } from "react";

import type { GroupingWay } from "@/lib/regroup";
import { useAppStore } from "@/store/useAppStore";

export function useGoOnWith(
  list: RefObject<HTMLElement | null>,
  /** The first group on the screen; null when there is none. */
  firstGroup: number | null,
  goToGroup: (groupNumber: number, align: "auto" | "center") => void
): (way: GroupingWay) => void {
  const grouping = useAppStore((s) => s.manifest.grouping);
  const changeGrouping = useAppStore((s) => s.changeGrouping);
  const [wanted, setWanted] = useState<GroupingWay | null>(null);

  useLayoutEffect(() => {
    if (wanted === null || wanted !== grouping || firstGroup === null) return;
    setWanted(null);
    goToGroup(firstGroup, "auto");
    // The button is gone; the keys of the list are read here.
    list.current?.focus();
  }, [wanted, grouping, firstGroup, goToGroup, list]);

  return useCallback(
    (way) => {
      setWanted(way);
      void changeGrouping(way).then(() => {
        if (useAppStore.getState().manifest.grouping !== way) setWanted(null);
      });
    },
    [changeGrouping]
  );
}
