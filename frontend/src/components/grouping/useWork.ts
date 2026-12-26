// How much work the list leaves in each way of grouping.
import { useEffect, useMemo } from "react";

import { countLook } from "@/lib/needsLook";
import { widerWays, type GroupingWay } from "@/lib/regroup";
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

/**
 * The nearest wider way that has groups of this kind, and how many. Null: there is none,
 * or it is not known yet. Reads those ways, so use it only where the answer is shown.
 */
export function useWider(kind: keyof Work): { way: GroupingWay; count: number } | null {
  const manifest = useAppStore((s) => s.manifest);
  const ready = useOtherWays((s) => s.ready);
  const readOtherWays = useAppStore((s) => s.readOtherWays);
  const { groups, grouping } = manifest;
  // Again after every change of the list: the numbers are about that list.
  useEffect(() => {
    void readOtherWays(widerWays(grouping));
  }, [groups, grouping, readOtherWays]);
  return useMemo(() => {
    for (const way of widerWays(manifest.grouping)) {
      const known = ifCurrent(ready[way], manifest);
      if (known === null) return null;
      const count = countLook(known.groups, manifest.confirmBelow ?? "high")[kind];
      if (count > 0) return { way, count };
    }
    return null;
  }, [manifest, ready, kind]);
}
