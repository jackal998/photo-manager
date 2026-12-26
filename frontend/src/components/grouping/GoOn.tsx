// What the pages without a group add: the way to more groups, and the line about the
// groups that ask for nothing. One place, because the list and "Decide one by one" have both.
import { wayText } from "@/components/grouping/groupingText";
import { useWider, useWork } from "@/components/grouping/useWork";
import { useT } from "@/i18n/useT";
import type { GroupingWay } from "@/lib/regroup";
import { useAppStore } from "@/store/useAppStore";
import { MAIN_GO_ON, MAIN_GROUP_WIDER, MAIN_SIMILAR_NOT_COUNTED } from "@/testids";

const BUTTON =
  "inline-flex max-w-full items-center rounded-[8px] border bg-white px-3 font-semibold hover:bg-panel-hover " +
  "focus:outline-none focus-visible:ring-2 focus-visible:ring-warm focus-visible:ring-offset-2";

interface GoOnProps {
  testid: string;
  className: string;
  onPick: (way: GroupingWay) => void;
}

/** "Go on with look-alikes and bursts: 8 more groups to look at". */
export function GoOnButton({ testid, className, onPick }: GoOnProps) {
  const t = useT();
  const wider = useWider("left");
  if (wider === null) return null;
  const params = { w: wayText(wider.way, t).inText, n: wider.count };
  return (
    <button
      type="button"
      data-testid={testid}
      onClick={() => onPick(wider.way)}
      className={`${BUTTON} border-warm text-warm-hover ${className}`}
    >
      {wider.count === 1
        ? t("web.grouping.go_on_singular", "Go on with {w}: 1 more group to look at", params)
        : t("web.grouping.go_on_plural", "Go on with {w}: {n} more groups to look at", params)}
    </button>
  );
}

/** "93 groups of similar photos are not counted here. Nothing has to be done in them." */
export function SimilarNotCounted({ testid, className }: Omit<GoOnProps, "onPick">) {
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

interface EmptyProps {
  onPick: (way: GroupingWay) => void;
}

/** The list with "Needs your look" on and no such group. */
export function NoneLeft({ onPick }: EmptyProps) {
  const t = useT();
  return (
    <>
      <p>{t("web.tree.none_left", "No group is left to look at.")}</p>
      <SimilarNotCounted testid={MAIN_SIMILAR_NOT_COUNTED} className="" />
      <GoOnButton testid={MAIN_GO_ON} className="min-h-8 text-[13px]" onPick={onPick} />
    </>
  );
}

/** The list with "Similar photos" on and no such group. */
export function NoneSimilar({ onPick }: EmptyProps) {
  const t = useT();
  const wider = useWider("similar");
  const none = t("web.tree.none_similar", "No similar photos in this grouping.");
  if (wider === null) return <p>{none}</p>;
  const params = { w: wayText(wider.way, t).inText, n: wider.count };
  return (
    <>
      <p>
        {none}{" "}
        {wider.count === 1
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
