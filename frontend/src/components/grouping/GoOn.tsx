// What the pages without a group add: the way to more groups, and the line about the
// groups that ask for nothing. One place, because the list and "Decide one by one" have both.
import { wayText } from "@/components/grouping/groupingText";
import { useWiderWays, useWork } from "@/components/grouping/useWork";
import { useT } from "@/i18n/useT";
import type { GroupingWay } from "@/lib/regroup";
import { cn } from "@/lib/utils";
import { useAppStore } from "@/store/useAppStore";
import { MAIN_GO_ON, MAIN_GROUP_WIDER, MAIN_SIMILAR_NOT_COUNTED } from "@/testids";

const BUTTON =
  "inline-flex max-w-full items-center rounded-[8px] border bg-white px-3 font-semibold hover:bg-panel-hover " +
  "focus:outline-none focus-visible:ring-2 focus-visible:ring-warm focus-visible:ring-offset-2";

type OnPick = (way: GroupingWay) => void;

/** What comes after this way: questions first, then what is only there to compare. */
function useNext() {
  return useWiderWays().find(({ left, fresh }) => left > 0 || fresh > 0) ?? null;
}

/** "Go on with look-alikes and bursts: 8 more groups to look at". Rare: what a wider way
 *  adds looks different, so the app does not ask about it. */
export function GoOnToLook({ testid, onPick }: { testid: string; onPick: OnPick }) {
  const t = useT();
  const next = useNext();
  if (next === null || next.left === 0) return null;
  const params = { w: wayText(next.way, t).inText, n: next.left };
  return (
    <button
      type="button"
      data-testid={testid}
      onClick={() => onPick(next.way)}
      className={`${BUTTON} min-h-11 border-warm text-[14px] text-warm-hover`}
    >
      {next.left === 1
        ? t("web.grouping.go_on_singular", "Go on with {w}: 1 more group to look at", params)
        : t("web.grouping.go_on_plural", "Go on with {w}: {n} more groups to look at", params)}
    </button>
  );
}

interface PartProps {
  testid: string;
  className?: string;
}

/** The user is done and may go on: "41 new groups of similar photos". */
export function GoOnToCompare({ testid, className, onPick }: PartProps & { onPick: OnPick }) {
  const t = useT();
  const next = useNext();
  if (next === null || next.left > 0) return null;
  const params = { w: wayText(next.way, t).inText, n: next.fresh };
  return (
    <div className={cn("flex w-full max-w-[620px] flex-col gap-3 border-t border-group-line pt-5", className)}>
      <p className="text-[14px] leading-[22px]">
        {t(
          "web.grouping.may_go_on",
          "You can stop here. If you like, go on: more photos that were taken together then share a group, so you can compare them and choose yourself."
        )}
        {next.isAllKept &&
          ` ${t("web.grouping.may_go_on_all_kept", "The app suggests to keep them all.")}`}
      </p>
      <button
        type="button"
        data-testid={testid}
        onClick={() => onPick(next.way)}
        className={`${BUTTON} min-h-11 border-[#d8c9ae] text-[14px] text-ink`}
      >
        {next.fresh === 1
          ? t("web.grouping.compare_singular", "Go on with {w}: 1 new group of similar photos", params)
          : t("web.grouping.compare_plural", "Go on with {w}: {n} new groups of similar photos", params)}
      </button>
    </div>
  );
}

/** "93 groups of similar photos are not counted here. Nothing has to be done in them." */
export function SimilarNotCounted({ testid, className }: PartProps) {
  const t = useT();
  const grouping = useAppStore((s) => s.manifest.grouping);
  const n = useWork(grouping as GroupingWay)?.similar ?? 0;
  if (n === 0) return null;
  return (
    <p data-testid={testid} className={className}>
      <span aria-hidden="true">◷</span>{" "}
      {n === 1
        ? t(
            "web.grouping.not_counted_singular",
            "1 group of similar photos is not counted here. Nothing has to be done in it."
          )
        : t(
            "web.grouping.not_counted_plural",
            "{n} groups of similar photos are not counted here. Nothing has to be done in them.",
            { n }
          )}
    </p>
  );
}

interface NoneLeftProps {
  onPick: OnPick;
  /** They open in "Decide one by one", from the list too. */
  onCompare: OnPick;
}

/** The list with "Needs your look" on and no such group. */
export function NoneLeft({ onPick, onCompare }: NoneLeftProps) {
  const t = useT();
  return (
    <>
      <p>{t("web.tree.none_left", "No group is left to look at.")}</p>
      <SimilarNotCounted testid={MAIN_SIMILAR_NOT_COUNTED} />
      <GoOnToLook testid={MAIN_GO_ON} onPick={onPick} />
      <GoOnToCompare testid={MAIN_GO_ON} onPick={onCompare} className="mt-2 items-center" />
    </>
  );
}

/** The list with "Similar photos" on and no such group. */
export function NoneSimilar({ onPick }: { onPick: OnPick }) {
  const t = useT();
  const wider = useWiderWays().find(({ similar }) => similar > 0);
  const none = t("web.tree.none_similar", "No similar photos in this grouping.");
  if (wider === undefined) return <p>{none}</p>;
  const params = { w: wayText(wider.way, t).inText, n: wider.similar };
  return (
    <>
      <p>
        {none}{" "}
        {wider.similar === 1
          ? t("web.grouping.wider_similar_singular", "With {w} there is 1 group.", params)
          : t("web.grouping.wider_similar_plural", "With {w} there are {n} groups.", params)}
      </p>
      <button
        type="button"
        data-testid={MAIN_GROUP_WIDER}
        onClick={() => onPick(wider.way)}
        className={`${BUTTON} min-h-8 border-hairline-input text-[13px] text-ink`}
      >
        {t("web.grouping.group_by", "Group {w}", params)}
      </button>
    </>
  );
}
