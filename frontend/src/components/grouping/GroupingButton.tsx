// "Grouping: look-alikes and bursts" at the left end of the status strip, and its panel.
// A way applies at once and asks nothing: it changes no mark, and its message has Undo.
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useEffect, useMemo, useState } from "react";

import type { ConfirmBelow } from "@/api/types";
import { GroupingPictures } from "@/components/grouping/GroupingPictures";
import { wayText } from "@/components/grouping/groupingText";
import { useT } from "@/i18n/useT";
import { listedGroups } from "@/lib/listed";
import { countLook } from "@/lib/needsLook";
import { GROUPING_WAYS, isKnownWay, type GroupingWay } from "@/lib/regroup";
import { ifCurrent, useOtherWays } from "@/store/otherWays";
import { useAppStore } from "@/store/useAppStore";
import {
  MAIN_GROUPING_BUTTON,
  MAIN_GROUPING_LOOK_ALIKES,
  MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS,
  MAIN_GROUPING_PANEL,
} from "@/testids";

const TESTID: Record<GroupingWay, string> = {
  look_alikes: MAIN_GROUPING_LOOK_ALIKES,
  look_alikes_and_bursts: MAIN_GROUPING_LOOK_ALIKES_AND_BURSTS,
};
const WIDEST = GROUPING_WAYS[GROUPING_WAYS.length - 1];
const NUMBER = "w-[104px] flex-none text-right";

interface Work {
  left: number;
  similar: number;
}

/** What the two switches would show in each way. Null: not read yet. */
function useWork(way: GroupingWay): Work | null {
  const manifest = useAppStore((s) => s.manifest);
  const ready = useOtherWays((s) => s.ready[way]);
  const groups =
    manifest.grouping === way ? manifest.groups : ifCurrent(ready, manifest)?.groups;
  const below: ConfirmBelow = manifest.confirmBelow ?? "high";
  return useMemo(() => (groups === undefined ? null : countLook(groups, below)), [groups, below]);
}

function WayRow({ way, onPick }: { way: GroupingWay; onPick: () => void }) {
  const t = useT();
  const work = useWork(way);
  const { name, help } = wayText(way, t);
  const unknown = t("web.grouping.unknown", "not counted yet");
  const left = t("web.grouping.left", "Groups that need your look");
  const similar = t("web.grouping.similar", "Similar photos, nothing to do");
  return (
    <DropdownMenu.RadioItem
      value={way}
      textValue={name}
      onSelect={onPick}
      data-testid={TESTID[way]}
      data-left={work?.left ?? ""}
      data-similar={work?.similar ?? ""}
      aria-label={`${name}. ${help} ${left}: ${work?.left ?? unknown}. ${similar}: ${work?.similar ?? unknown}.`}
      className={
        "group flex cursor-pointer items-center gap-[14px] border-t border-hairline px-4 py-[14px] " +
        "outline-none data-[state=checked]:bg-select data-[highlighted]:ring-2 " +
        "data-[highlighted]:ring-inset data-[highlighted]:ring-warm"
      }
    >
      <span
        aria-hidden="true"
        className={
          "inline-flex h-4 w-4 flex-none items-center justify-center rounded-full border-[1.5px] " +
          "border-ink-muted bg-panel group-data-[state=checked]:border-warm"
        }
      >
        <DropdownMenu.ItemIndicator className="h-2 w-2 rounded-full bg-warm" />
      </span>
      <GroupingPictures way={way} />
      <span className="min-w-0 flex-1">
        <span className="block font-bold">{name}</span>
        <span className="block text-[12px] leading-[17px] text-ink-muted">{help}</span>
      </span>
      <span className={`${NUMBER} text-[16px] font-bold`}>⚑ {work?.left ?? "–"}</span>
      <span className={`${NUMBER} text-[16px] text-ink-muted`}>◷ {work?.similar ?? "–"}</span>
    </DropdownMenu.RadioItem>
  );
}

export function GroupingButton({ className }: { className: string }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const grouping = useAppStore((s) => s.manifest.grouping);
  const groups = useAppStore((s) => s.manifest.groups);
  const isScanning = useAppStore((s) => s.scan.status === "running");
  const changeGrouping = useAppStore((s) => s.changeGrouping);
  const readOtherWays = useAppStore((s) => s.readOtherWays);

  // Again when the list changes under the open panel: its numbers are about that list.
  useEffect(() => {
    if (open) void readOtherWays(GROUPING_WAYS);
  }, [open, groups, readOtherWays]);

  if (!isKnownWay(grouping)) return null;
  // A stricter way can leave no group at all; then this is the only way back.
  const isEmpty = listedGroups(groups).length === 0 && grouping === WIDEST;

  return (
    <DropdownMenu.Root open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger
        data-testid={MAIN_GROUPING_BUTTON}
        disabled={isScanning || isEmpty}
        className={
          `${className} truncate font-semibold max-[960px]:max-w-[130px] ` +
          "data-[state=open]:border-warm data-[state=open]:bg-select"
        }
      >
        {t("web.grouping.button", "Grouping: {w}", { w: wayText(grouping, t).inText })}{" "}
        <span aria-hidden="true">▴</span>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          side="top"
          align="start"
          sideOffset={6}
          collisionPadding={8}
          data-testid={MAIN_GROUPING_PANEL}
          aria-label={t("web.grouping.title", "Which photos go into one group?")}
          className={
            "z-50 w-[760px] max-w-[calc(100vw-16px)] overflow-hidden rounded-[12px] border " +
            "border-hairline-input bg-panel text-[13px] text-ink shadow-lg"
          }
        >
          <div className="flex items-end gap-[14px] px-4 pb-[10px] pt-[14px]">
            <span className="flex-1 text-[15px] font-bold">
              {t("web.grouping.title", "Which photos go into one group?")}
            </span>
            <span className={`${NUMBER} text-[11px] leading-[14px] text-ink-muted`}>
              {t("web.grouping.left", "Groups that need your look")}
            </span>
            <span className={`${NUMBER} text-[11px] leading-[14px] text-ink-muted`}>
              {t("web.grouping.similar", "Similar photos, nothing to do")}
            </span>
          </div>
          <DropdownMenu.RadioGroup value={grouping}>
            {GROUPING_WAYS.map((way) => (
              <WayRow key={way} way={way} onPick={() => void changeGrouping(way)} />
            ))}
          </DropdownMenu.RadioGroup>
          <p className="border-t border-hairline bg-titlebar px-4 py-[10px] text-[12px] text-ink-muted">
            <span aria-hidden="true">✓</span>{" "}
            {t(
              "web.grouping.foot",
              "The app suggests to keep photos taken at different moments. Changing this needs no new scan and changes no mark."
            )}
          </p>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
