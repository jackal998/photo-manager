// Status bar — the 30px footer strip (#878 layout slice TB; closes #906).
//
// Extracted from App.tsx and given the layout REPLY's §"Status bar (F11, F12)"
// spec. Two structural rules the plan called out as the trap here:
//
//   * **The 30px is the STRIP, not the <footer>.** Three error lines already
//     stack in this footer (#712 manifest error, the #430 reveal error), and a
//     fixed-height footer would clip them. So the height sits on the strip
//     `<div>` and the error rows are siblings BELOW it, inside the same footer
//     surface. s74 reads the footer's background through
//     `[data-testid=main-status-bar].closest('footer')`, which still resolves.
//   * **`<p data-testid={MAIN_STATUS_BAR}>` keeps its element identity** — it
//     is the summary text and nothing else, so the new figures beside it are
//     their own elements rather than extra words inside it.
//
// The two figures are #906: «the reclaim total and the delete count are the two
// numbers that make the status bar worth its 30px — they are the running answer
// to "is this session worth continuing"». They count the WHOLE manifest, not
// the filtered view (lib/deleteTotals.ts explains why).

import { useMemo } from "react";
import { useT } from "@/i18n/useT";
import { useAppStore } from "@/store/useAppStore";
import { describeApiError } from "@/lib/apiErrorText";
import { formatBytes } from "@/lib/format";
import { deleteTotals } from "@/lib/deleteTotals";
import { countLook } from "@/lib/needsLook";
import { OpenButton } from "@/components/decide/OpenButton";
import { GroupingButton } from "@/components/grouping/GroupingButton";
import type { Density } from "@/lib/density";
import {
  MAIN_DENSITY_COMFORTABLE,
  MAIN_DENSITY_COMPACT,
  MAIN_DENSITY_TOGGLE,
  MAIN_EXECUTE_ERROR,
  MAIN_STATUS_BAR,
  MAIN_STATUS_ERROR,
  MAIN_STATUS_DELETE_COUNT,
  MAIN_STATUS_HANDLED,
  MAIN_STATUS_SIMILAR,
  MAIN_STATUS_NEEDS_LOOK,
  MAIN_STATUS_RECLAIM,
  MAIN_STATUS_STRIP,
} from "@/testids";

type Translate = (
  key: string,
  fallback: string,
  params?: Record<string, string | number>
) => string;

/**
 * Secondary technical line under a status-bar error (copy audit S2).
 *
 * Rendered INSIDE the existing alert paragraph (as a block span, not a new
 * paragraph) so `main-status-error` / `main-execute-error` still carry the
 * whole message and no testid or layout box is added. Renders nothing when
 * the failure is fully described by its sentence.
 */
function ApiErrorDetail({ raw, t }: { raw: string; t: Translate }) {
  const { detail } = describeApiError(raw, t);
  if (detail === null) return null;
  return (
    <span className="block text-xs text-ink-muted">
      {t("web.error.technical_detail", "Details: {detail}", { detail })}
    </span>
  );
}

// «track bg #fffdf9, border 1px #e7ddcd, radius 7px, padding 2px; buttons
// height 22px, radius 5px, padding 0 10px, font 11px/600; selected bg #a85a2c
// text #ffffff, unselected transparent text #6b6358».
const DENSITY_BTN =
  "h-[22px] rounded-[5px] px-[10px] text-[11px] font-semibold leading-none " +
  "focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-warm";

// The two switches that narrow the list: 24px, on = the selection tint in 600.
const SWITCH_BTN =
  "h-[24px] flex-shrink-0 whitespace-nowrap rounded-[8px] border border-hairline-input " +
  "px-[10px] text-[12px] leading-none text-ink disabled:opacity-40 " +
  "focus:outline-none focus-visible:ring-2 focus-visible:ring-warm";
const switchTone = (on: boolean) =>
  on ? "bg-select font-semibold" : "bg-panel hover:bg-panel-hover";

function DensityToggle() {
  const t = useT();
  const density = useAppStore((s) => s.resultView.density);
  const setDensity = useAppStore((s) => s.setDensity);

  const options: { value: Density; testid: string; key: string; fallback: string }[] = [
    {
      value: "comfortable",
      testid: MAIN_DENSITY_COMFORTABLE,
      key: "web.density.comfortable",
      fallback: "Comfortable",
    },
    {
      value: "compact",
      testid: MAIN_DENSITY_COMPACT,
      key: "web.density.compact",
      fallback: "Compact",
    },
  ];

  return (
    <div
      data-testid={MAIN_DENSITY_TOGGLE}
      role="group"
      aria-label={t("web.density.aria", "Row density")}
      className="flex items-center gap-0.5 rounded-[7px] border border-hairline bg-panel p-[2px]"
    >
      {options.map((opt) => (
        <button
          key={opt.value}
          type="button"
          data-testid={opt.testid}
          aria-pressed={density === opt.value}
          onClick={() => setDensity(opt.value)}
          className={`${DENSITY_BTN} ${
            density === opt.value
              ? "bg-warm text-white"
              : "bg-transparent text-ink-muted hover:text-ink"
          }`}
        >
          {t(opt.key, opt.fallback)}
        </button>
      ))}
    </div>
  );
}

export interface StatusBarProps {
  /** The existing summary sentence ("3 groups · 9 files", "Scanning…", …). */
  statusText: string;
}

export function StatusBar({ statusText }: StatusBarProps) {
  const t = useT();
  const manifest = useAppStore((s) => s.manifest);
  const executeError = useAppStore((s) => s.execute.executeError);
  const executeOpen = useAppStore((s) => s.execute.executeOpen);
  const { count: deleteCount, bytes: deleteBytes, notInList } = deleteTotals(manifest.groups);
  // PR-3 — the switches count groups over the whole manifest, like the delete
  // counter, so they read the same with a filter on or off.
  const needsLookOnly = useAppStore((s) => s.resultView.needsLookOnly ?? false);
  const setNeedsLookOnly = useAppStore((s) => s.setNeedsLookOnly);
  const handledOnly = useAppStore((s) => s.resultView.handledOnly ?? false);
  const setHandledOnly = useAppStore((s) => s.setHandledOnly);
  const similarOnly = useAppStore((s) => s.resultView.similarOnly ?? false);
  const setSimilarOnly = useAppStore((s) => s.setSimilarOnly);
  const { groups, confirmBelow } = manifest;
  const look = useMemo(
    () => countLook(groups, confirmBelow ?? "high"),
    [groups, confirmBelow]
  );

  // Both figures render together, at zero as well, whenever a manifest is
  // loaded — the same "never moves" reasoning as the danger CTA. A counter that
  // appears only once it is non-zero cannot be checked for "did that write land".
  const showTotals = manifest.path !== null;

  return (
    <footer className="shrink-0 border-t border-hairline bg-titlebar">
      {/* «height 30px, padding 0 16px, gap 14px, font 11.5px, colour #6b6358».
          Room at 1280: first the size goes, then the key on "Decide one by one", then the
          files. The grouping button, the number to delete and the three switches never do. */}
      <div
        data-testid={MAIN_STATUS_STRIP}
        className="flex h-[30px] items-center gap-[14px] px-4 text-[11.5px] text-ink-muted max-[960px]:gap-1.5"
      >
        {showTotals && <GroupingButton className={`${SWITCH_BTN} bg-panel hover:bg-panel-hover`} />}
        <p data-testid={MAIN_STATUS_BAR} className="min-w-[5rem] truncate max-[1400px]:min-w-0">
          {statusText}
        </p>
        {showTotals && (
          <>
            <span
              data-testid={MAIN_STATUS_DELETE_COUNT}
              className="whitespace-nowrap font-semibold text-danger-warm"
            >
              {notInList === 0
                ? t("web.status.marked_to_delete", "⊗ {count} marked to delete", {
                    count: deleteCount,
                  })
                : t("web.status.marked_not_in_list", "⊗ {n} to delete ({m} not in this list)", {
                    n: deleteCount,
                    m: notInList,
                  })}
            </span>
            <span
              data-testid={MAIN_STATUS_RECLAIM}
              className="whitespace-nowrap max-[1500px]:hidden"
            >
              {t("web.status.reclaims", "↺ reclaims {size}", {
                size: formatBytes(deleteBytes),
              })}
            </span>
          </>
        )}
        <span className="min-w-0 flex-1" />
        <button
          type="button"
          aria-pressed={needsLookOnly}
          data-testid={MAIN_STATUS_NEEDS_LOOK}
          title={t(
            "web.status.needs_look_tip",
            "Show only the groups you still have to look at: confidence below your confirm threshold (Advanced settings), not handled yet. Click again to show all."
          )}
          disabled={look.left === 0 && !needsLookOnly}
          onClick={() => setNeedsLookOnly(!needsLookOnly)}
          className={`${SWITCH_BTN} ${switchTone(needsLookOnly)}`}
        >
          {t("web.status.needs_look", "⚑ Needs your look · {count}", {
            count: look.left,
          })}
        </button>
        <button
          type="button"
          aria-pressed={handledOnly}
          data-testid={MAIN_STATUS_HANDLED}
          title={t(
            "web.status.handled_tip",
            "Show only the groups you have decided. Click again to show all."
          )}
          disabled={!showTotals && !handledOnly}
          onClick={() => setHandledOnly(!handledOnly)}
          className={`${SWITCH_BTN} ${switchTone(handledOnly)}`}
        >
          {t("web.status.handled", "✓ Handled · {count}", { count: look.handled })}
        </button>
        <button
          type="button"
          aria-pressed={similarOnly}
          data-testid={MAIN_STATUS_SIMILAR}
          title={t(
            "web.status.similar_tip",
            "Show only the groups of photos taken at different moments. The app suggests to keep them all. Click again to show all."
          )}
          disabled={!showTotals && !similarOnly}
          onClick={() => setSimilarOnly(!similarOnly)}
          className={`${SWITCH_BTN} ${switchTone(similarOnly)}`}
        >
          {t("web.status.similar", "◷ Similar photos · {count}", { count: look.similar })}
        </button>
        <OpenButton
          disabled={similarOnly ? look.similar === 0 : look.left + look.handled === 0}
        />
        {/* «Right-aligned, because it is a view preference and belongs
            furthest from the data.» */}
        <span className="whitespace-nowrap text-ink-hairline max-[1580px]:hidden">
          {t("web.density.label", "Density")}
        </span>
        <div className="contents max-[1240px]:hidden">
          <DensityToggle />
        </div>
      </div>

      {/* Additive error line (#712): manifest.error is written by ~9 store
          actions (failed load / decision / lock / prune / save) but was
          rendered nowhere. Shown BELOW the 30px strip — without masking the
          summary — so the failure is visible and the strip keeps its height. */}
      {manifest.error !== null && (
        <p
          data-testid={MAIN_STATUS_ERROR}
          role="alert"
          className="px-4 py-1 text-sm text-danger-warm"
        >
          {t("web.status.manifest_failed", "Manifest error: {error}", {
            error: describeApiError(manifest.error, t).message,
          })}
          <ApiErrorDetail raw={manifest.error} t={t} />
        </p>
      )}
      {/* Additive error line: execute.executeError is written by
          revealInExplorer ("Open folder" in the main-tree context menu) on a
          failed reveal, but the ONLY other consumer was ExecuteDialog — which
          isn't mounted/visible unless the user already has it open. Shown here
          so a reveal failure from the main tree is visible. Suppressed while
          the Execute dialog IS open to avoid showing the same message twice. */}
      {executeError !== null && !executeOpen && (
        <p
          data-testid={MAIN_EXECUTE_ERROR}
          role="alert"
          className="px-4 py-1 text-sm text-danger-warm"
        >
          {t("web.status.execute_failed", "Action error: {error}", {
            error: describeApiError(executeError, t).message,
          })}
          <ApiErrorDetail raw={executeError} t={t} />
        </p>
      )}
    </footer>
  );
}
