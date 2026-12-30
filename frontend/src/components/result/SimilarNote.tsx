// The line above the list while "Similar photos" is on: what these are, and that
// nothing has to be done. A group among them can also hold a sure copy that nobody has
// marked; the line says that too, so the copy is not passed by.

import { useMemo } from "react";

import { useT } from "@/i18n/useT";
import { listedGroups } from "@/lib/listed";
import { groupLook, hasCopyToMark } from "@/lib/needsLook";
import { useAppStore } from "@/store/useAppStore";
import { MAIN_SIMILAR_NOTE } from "@/testids";

export function SimilarNote() {
  const t = useT();
  const isOn = useAppStore((s) => s.resultView.similarOnly ?? false);
  const groups = useAppStore((s) => s.manifest.groups);
  const below = useAppStore((s) => s.manifest.confirmBelow ?? "high");
  const withCopy = useMemo(
    () =>
      isOn
        ? listedGroups(groups).filter((g) => groupLook(g, below) === "similar" && hasCopyToMark(g.items)).length
        : 0,
    [isOn, groups, below]
  );
  if (!isOn) return null;
  return (
    <p
      data-testid={MAIN_SIMILAR_NOTE}
      className="flex min-h-9 flex-shrink-0 items-center gap-2 border-b border-hairline bg-panel px-4 py-1.5 text-[13px] leading-5 text-ink"
    >
      <span aria-hidden="true">◷</span>
      <span>
        {withCopy === 0
          ? t(
              "web.status.similar_note",
              "Photos taken at different moments. The app suggests to keep them all. Nothing to do here, unless you want to choose yourself."
            )
          : t(
              "web.status.similar_note_copies",
              "Photos taken at different moments. The app suggests to keep them all. Groups that also hold a copy not marked yet: {n}. Keep best · delete rest marks it.",
              { n: withCopy }
            )}
      </span>
    </p>
  );
}
