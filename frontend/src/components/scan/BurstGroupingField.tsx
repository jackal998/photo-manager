// How new lists are grouped: a setting of the scan dialog, and its state. A scan stores
// both ways; the setting only says in which one the new list opens. Its key and values
// are older than that (core/services/burst_grouping.py).
// Kept out of ScanDialog.tsx, which is already over the file-size cap.
// Ruling: design/archive/requests/REPLY 1 - grouping levels and similar photos 2026-12-26.md.

import { useCallback, useRef, useState } from "react";
import { patchSettings } from "@/api/client";
import type { BurstGrouping } from "@/api/types";
import { useT } from "@/i18n/useT";
import {
  SCAN_BURST_GROUPING,
  SCAN_BURST_GROUPING_CAMERA_RUN,
  SCAN_BURST_GROUPING_CONTENT,
  SCAN_BURST_GROUPING_ERROR,
} from "@/testids";

const DEFAULT_BURST_GROUPING: BurstGrouping = "camera_run";

interface BurstGroupingState {
  value: BurstGrouping;
  saveFailed: boolean;
  /** Show the user's pick and save it; a failed save goes back to the saved value. */
  change: (next: BurstGrouping) => void;
  /** Take the stored value; a pick made before the settings arrived wins. */
  load: (loaded: unknown) => void;
  /** Back to the default, for a freshly opened dialog. */
  reset: () => void;
}

export function useBurstGrouping(): BurstGroupingState {
  const [value, setValue] = useState<BurstGrouping>(DEFAULT_BURST_GROUPING);
  const [saveFailed, setSaveFailed] = useState(false);
  const saved = useRef<BurstGrouping>(DEFAULT_BURST_GROUPING);
  // Number of the newest pick: an older save that settles late changes nothing
  // on screen.
  const pick = useRef(0);
  // The radio shows a pick that has not failed, so a loaded value must not replace it.
  const picked = useRef(false);
  // A pick was saved since the dialog opened, so a loaded value is out of date.
  const stored = useRef(false);
  // Number of the newest pick that was saved: answers can arrive in another order.
  const lastSaved = useRef(0);

  const change = useCallback((next: BurstGrouping) => {
    const mine = ++pick.current;
    picked.current = true;
    setValue(next);
    setSaveFailed(false);
    patchSettings({ "scan.burst_grouping": next }).then(
      () => {
        if (mine < lastSaved.current) return;
        lastSaved.current = mine;
        saved.current = next;
        stored.current = true;
        if (!picked.current) setValue(next);
      },
      (err) => {
        console.warn("Failed to persist burst grouping:", err);
        if (pick.current !== mine) return;
        picked.current = false;
        setValue(saved.current);
        setSaveFailed(true);
      }
    );
  }, []);

  const load = useCallback((loaded: unknown) => {
    if (loaded !== "camera_run" && loaded !== "content") return;
    if (stored.current) return;
    saved.current = loaded;
    if (!picked.current) setValue(loaded);
  }, []);

  const reset = useCallback(() => {
    pick.current += 1; // a save from before the reopening must not touch this one
    picked.current = false;
    stored.current = false;
    saved.current = DEFAULT_BURST_GROUPING;
    setValue(DEFAULT_BURST_GROUPING);
    setSaveFailed(false);
  }, []);

  return { value, saveFailed, change, load, reset };
}

const OPTIONS: readonly {
  value: BurstGrouping;
  testid: string;
  label: string;
  labelDefault: string;
  help: string;
  helpDefault: string;
}[] = [
  {
    value: "camera_run",
    testid: SCAN_BURST_GROUPING_CAMERA_RUN,
    label: "web.scan.burst_grouping_camera_run",
    labelDefault: "Look-alikes and bursts",
    help: "web.scan.burst_grouping_camera_run_help",
    helpDefault:
      "Also photos that look different but were taken together: in a burst, or after the camera moved a little.",
  },
  {
    value: "content",
    testid: SCAN_BURST_GROUPING_CONTENT,
    label: "web.scan.burst_grouping_content",
    labelDefault: "Look-alikes",
    help: "web.scan.burst_grouping_content_help",
    helpDefault:
      "Photos that look the same or nearly the same: copies, but also photos taken at different moments.",
  },
];

interface BurstGroupingFieldProps {
  state: BurstGroupingState;
  disabled: boolean;
}

export function BurstGroupingField({ state, disabled }: BurstGroupingFieldProps) {
  const t = useT();
  return (
    <fieldset
      disabled={disabled}
      className="mt-1 flex min-w-0 flex-col gap-3 border-t border-hairline-soft pt-3"
      data-testid={SCAN_BURST_GROUPING}
    >
      {/* Floated, so the legend sits under the divider like the Rules heading
          and not on it, which is where a browser draws a legend. */}
      <legend className="float-left w-full text-sm font-medium text-ink">
        {t("web.scan.burst_grouping_label", "How new lists are grouped")}
      </legend>
      {OPTIONS.map((option) => (
        <div key={option.value} className="flex flex-col gap-1">
          <label className="flex items-center gap-2 text-sm text-ink select-none">
            <input
              type="radio"
              name="scan-burst-grouping"
              value={option.value}
              checked={state.value === option.value}
              onChange={() => state.change(option.value)}
              aria-describedby={`${option.testid}-help`}
              className="h-4 w-4 flex-shrink-0 accent-warm"
              data-testid={option.testid}
            />
            {t(option.label, option.labelDefault)}
          </label>
          <p id={`${option.testid}-help`} className="pl-6 text-xs text-ink-muted">
            {t(option.help, option.helpDefault)}
          </p>
        </div>
      ))}
      <p className="text-xs text-ink-muted">
        {t(
          "web.scan.burst_grouping_applies",
          "You can change it in the list at any time, without a new scan. The list on screen does not change."
        )}
      </p>
      {state.saveFailed && (
        <p
          role="alert"
          className="text-xs text-danger-warm"
          data-testid={SCAN_BURST_GROUPING_ERROR}
        >
          {t("web.scan.burst_grouping_error", "Could not save this setting.")}
        </p>
      )}
    </fieldset>
  );
}
