// SettingsDialog — minimal dialog for the three server-allowlisted settings.
//
// Controlled by parent (open/onOpenChange). On open it calls store.loadSettings()
// to get current values. Save calls store.saveSettings(updates) then closes.

import { useState, useEffect, useCallback } from "react";

import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useAppStore } from "@/store/useAppStore";
import { useT } from "@/i18n/useT";
import { normalizePrunePref, type PrunePref } from "@/lib/prune";
import {
  DLGE_SETTINGS_CANCEL,
  DLGE_SETTINGS_DIALOG,
  DLGE_SETTINGS_PRUNE_SELECT,
  DLGE_SETTINGS_SAVE,
} from "@/testids";

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export interface SettingsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function SettingsDialog({ open, onOpenChange }: SettingsDialogProps) {
  const settings = useAppStore((s) => s.settings);
  const loadSettings = useAppStore((s) => s.loadSettings);
  const saveSettings = useAppStore((s) => s.saveSettings);
  const t = useT();

  // Local editable copies of the three keys.
  const [prunePref, setPrunePref] = useState<PrunePref>("ask");
  const [autotuneReadKnee, setAutotuneReadKnee] = useState<boolean>(true);
  // sorting.defaults is unknown shape — edit as a JSON string.
  const [sortingDefaultsRaw, setSortingDefaultsRaw] = useState<string>("");
  const [sortingError, setSortingError] = useState<string | null>(null);

  // Load settings when dialog opens.
  useEffect(() => {
    if (open) {
      void loadSettings();
    }
  }, [open, loadSettings]);

  // Sync local state when settings values arrive from the store.
  useEffect(() => {
    if (!open) return;
    const v = settings.values;
    setPrunePref(normalizePrunePref(v["ui.prune_singletons"]));
    // Never saved means on, as in the Scan dialog.
    setAutotuneReadKnee(v["ui.scan_dialog.autotune_read_knee"] !== false);
    setSortingDefaultsRaw(
      v["sorting.defaults"] !== null
        ? JSON.stringify(v["sorting.defaults"], null, 2)
        : ""
    );
    setSortingError(null);
  }, [open, settings.values]);

  const handleSave = useCallback(() => {
    // Validate sorting.defaults JSON.
    let sortingDefaults: unknown = null;
    if (sortingDefaultsRaw.trim() !== "") {
      try {
        sortingDefaults = JSON.parse(sortingDefaultsRaw) as unknown;
      } catch {
        setSortingError(
          t(
            "web.settings.sorting_invalid_json",
            "Invalid JSON — the sorting defaults were not saved."
          )
        );
        return;
      }
    }
    setSortingError(null);

    const updates: Partial<{
      "sorting.defaults": unknown;
      "ui.prune_singletons": unknown;
      "ui.scan_dialog.autotune_read_knee": unknown;
    }> = {
      "sorting.defaults": sortingDefaults,
      "ui.prune_singletons": prunePref,
      "ui.scan_dialog.autotune_read_knee": autotuneReadKnee,
    };

    void saveSettings(updates).then(() => {
      onOpenChange(false);
    });
  }, [sortingDefaultsRaw, prunePref, autotuneReadKnee, saveSettings, onOpenChange]);

  const handleCancel = useCallback(() => {
    onOpenChange(false);
  }, [onOpenChange]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid={DLGE_SETTINGS_DIALOG} className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t("web.settings.title", "Settings")}</DialogTitle>
        </DialogHeader>

        <div className="mt-4 flex flex-col gap-4">
          {/* ui.prune_singletons — 3-value enum (#686) */}
          {/* Copy audit ST1: the raw settings-file key used to sit inside the
              visible label. It now lives in the row's hover description, so
              the label reads as copy and the key is still discoverable. */}
          <label
            className="flex items-center gap-2 text-sm"
            title={t(
              "web.settings.prune_singletons_desc",
              "Execute or Skip now can leave only one file of a group. This sets whether that file then leaves the list too. The file itself stays on disk. Config key: ui.prune_singletons"
            )}
          >
            <span className="min-w-0">
              {t("web.settings.prune_singletons_label", "Prune singletons")}
            </span>
            <select
              data-testid={DLGE_SETTINGS_PRUNE_SELECT}
              value={prunePref}
              onChange={(e) => setPrunePref(normalizePrunePref(e.target.value))}
              className="rounded border border-hairline-input px-2 py-1 text-sm focus:outline-none focus:ring-2 focus:ring-warm"
            >
              <option value="ask">
                {t("web.settings.prune_ask", "Ask each time")}
              </option>
              <option value="always">
                {t("web.settings.prune_always", "Always prune")}
              </option>
              <option value="never">
                {t("web.settings.prune_never", "Never prune")}
              </option>
            </select>
          </label>

          {/* ui.scan_dialog.autotune_read_knee */}
          {/* Same toggle as the Scan dialog's Advanced settings row, so it
              takes the same words (copy audit ST1). */}
          <label
            className="flex items-center gap-2 text-sm"
            title={t(
              "web.settings.autotune_read_knee_desc",
              "Measure each device's best read concurrency at scan start instead of a fixed guess. On by default; never changes results. Config key: ui.scan_dialog.autotune_read_knee"
            )}
          >
            <Checkbox
              checked={autotuneReadKnee}
              onCheckedChange={(checked) =>
                setAutotuneReadKnee(checked === true)
              }
            />
            {t(
              "web.settings.autotune_read_knee_label",
              "Auto-tune reader concurrency (experimental)"
            )}
          </label>

          {/* sorting.defaults — raw JSON textarea */}
          <div className="flex flex-col gap-1">
            <label
              htmlFor="settings-sorting-defaults"
              className="text-sm font-medium text-ink"
              title={t(
                "web.settings.sorting_defaults_desc",
                "Default sort columns, as a JSON array. Config key: sorting.defaults"
              )}
            >
              {t("web.settings.sorting_defaults_label", "Sorting defaults")}
            </label>
            <textarea
              id="settings-sorting-defaults"
              rows={4}
              value={sortingDefaultsRaw}
              onChange={(e) => {
                setSortingDefaultsRaw(e.target.value);
                setSortingError(null);
              }}
              // Copy audit ST2: the literal word "null" read as a bug rather
              // than a hint; an empty array is this key's actual default.
              placeholder={t("web.settings.sorting_placeholder", "[]")}
              className="rounded border border-hairline-input px-3 py-1.5 font-mono text-xs focus:outline-none focus:ring-2 focus:ring-warm"
            />
            {sortingError !== null && (
              <p role="alert" className="text-xs text-danger-warm">
                {sortingError}
              </p>
            )}
          </div>
        </div>

        <DialogFooter className="mt-6">
          <Button
            type="button"
            variant="outline"
            data-testid={DLGE_SETTINGS_CANCEL}
            onClick={handleCancel}
          >
            {t("web.settings.cancel", "Cancel")}
          </Button>
          <Button
            type="button"
            data-testid={DLGE_SETTINGS_SAVE}
            disabled={settings.loading}
            onClick={handleSave}
          >
            {t("web.settings.save", "Save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
