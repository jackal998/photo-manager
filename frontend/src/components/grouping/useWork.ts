// How much work the list leaves in each way of grouping.
import { useEffect, useMemo } from "react";

import { countLook, hasCopyToMark } from "@/lib/needsLook";
import { newSimilar, widerWays, type GroupingWay } from "@/lib/regroup";
import { ifCurrent, useOtherWays } from "@/store/otherWays";
import { useAppStore } from "@/store/useAppStore";

interface Work {
  /** Groups that need a look. */
  left: number;
  /** Groups of similar photos, where nothing has to be done. */
  similar: number;
}

/** What the two switches would show in `way`. Null: not read yet. */
export function useWork(way: GroupingWay): Work | null {
  const manifest = useAppStore((s) => s.manifest);
  const ready = useOtherWays((s) => s.ready[way]);
  const groups =
    manifest.grouping === way ? manifest.groups : ifCurrent(ready, manifest)?.groups;
  const below = manifest.confirmBelow ?? "high";
  return useMemo(() => (groups === undefined ? null : countLook(groups, below)), [groups, below]);
}

interface WiderWay extends Work {
  way: GroupingWay;
  /** Those of `similar` that this way brings together and the way in use does not. */
  fresh: number;
  /** The app would mark nothing in those. */
  isAllKept: boolean;
}

/**
 * The wider ways, the nearest first, as far as they are known. Reads them, so use it only
 * where the answer is shown.
 */
export function useWiderWays(): readonly WiderWay[] {
  const manifest = useAppStore((s) => s.manifest);
  const ready = useOtherWays((s) => s.ready);
  const readOtherWays = useAppStore((s) => s.readOtherWays);
  const { groups, grouping } = manifest;
  // Again after every change of the list: the numbers are about that list.
  useEffect(() => {
    void readOtherWays(widerWays(grouping));
  }, [groups, grouping, readOtherWays]);
  return useMemo(() => {
    const below = manifest.confirmBelow ?? "high";
    const known: WiderWay[] = [];
    for (const way of widerWays(manifest.grouping)) {
      const wider = ifCurrent(ready[way], manifest)?.groups;
      if (wider === undefined) break;
      const { left, similar } = countLook(wider, below);
      const news = newSimilar(manifest.groups, wider, below);
      const isAllKept = !news.some((group) => hasCopyToMark(group.items));
      known.push({ way, left, similar, fresh: news.length, isAllKept });
    }
    return known;
  }, [manifest, ready]);
}
