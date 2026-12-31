// ScanDialog — modal dialog for configuring and starting a scan.
//
// SSE mounting decision: useScanSSE is called in App (the parent), NOT here.
// Reason: the SSE stream must survive dialog close — if the user dismisses
// the dialog while a scan is running, we still need to ingest events and
// auto-load the manifest on "finished". Mounting here would disconnect the
// EventSource on unmount. The parent mounts useScanSSE(scan.taskId) once.
//
// Props contract:
//   open: boolean            — controlled by parent (main toolbar Scan button)
//   onOpenChange: (open: boolean) => void   — fed to Radix Dialog.Root

import { useState, useEffect, useCallback, useRef } from "react";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";

import { useAppStore } from "@/store/useAppStore";
import { useT } from "@/i18n/useT";
import { formatEta, isEtaReady } from "@/lib/scanProgress";
import { getSettings, patchSettings } from "@/api/client";
import type { ConfirmBelow, RuleToggles, WebScanRequest } from "@/api/types";
import { DEFAULT_RULES, rulesFromSettings } from "@/lib/ruleToggles";
import { BurstGroupingField, useBurstGrouping } from "./scan/BurstGroupingField";
import { ScanRulesBlock } from "./scan/ScanRulesBlock";
import {
  SCAN_ADD_SOURCE,
  SCAN_ADVANCED,
  SCAN_AGGRESSIVE_DELETE,
  SCAN_AUTO_SELECT,
  SCAN_CONFIRM_BELOW,
  SCAN_AUTOTUNE,
  SCAN_READ_EVERY_FILE,
  SCAN_CLOUD_ANALYSIS_OPT_IN,
  SCAN_COLOR_THRESHOLD,
  SCAN_DHASH_PARITY_NOTE,
  SCAN_DHASH_THRESHOLD,
  SCAN_DIALOG,
  SCAN_EMPTY_MESSAGE,
  SCAN_OUTPUT_PATH,
  SCAN_OUTPUT_BROWSE,
  SCAN_PHASH_PARITY_NOTE,
  SCAN_PHASH_THRESHOLD,
  SCAN_SOURCE_LIST,
  SCAN_START_BUTTON,
} from "@/testids";

import { SourceRow, type SourceEntry } from "./scan/SourceRow";
import { ScanProgress } from "./scan/ScanProgress";
import { FsBrowser } from "./FsBrowser";
import { RescanConfirmDialog } from "./dialogs/RescanConfirmDialog";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

let _nextId = 0;
function nextId(): string {
  return String((_nextId += 1));
}

// #896 — a new source row includes subfolders by default, as Qt's
// _SourceListWidget.add_entry did (recursive=True). With the box unticked, a
// folder whose photos all sit in subfolders scanned 0 files.
function blankSource(): SourceEntry {
  return { id: nextId(), label: "", path: "", recursive: true };
}

/** Split a path into its directory and final segment (for save-mode picker). */
function splitPath(p: string): { dir: string | undefined; name: string } {
  const trimmed = p.trim();
  const m = /^(.*)[/\\]([^/\\]*)$/.exec(trimmed);
  if (m !== null) return { dir: m[1], name: m[2] };
  return { dir: undefined, name: trimmed };
}

const DEFAULT_OUTPUT_NAME = "migration_manifest.sqlite";

// Grouping-sensitivity threshold defaults — mirror Qt ScanDialog's slider
// defaults exactly (#736). Per-scan only: read at scan-start, never persisted
// (s23b_verify_settings.py hard-asserts their absence from GET /api/settings).
const DEFAULT_PHASH_THRESHOLD = 10;
const DEFAULT_DHASH_THRESHOLD = 10;
const DEFAULT_MEAN_COLOR_THRESHOLD = 30;

// Near-duplicate Hamming-distance range for the pHash + dHash inputs (#823).
// Mirrors Qt's NEAR_DUP_THRESHOLD_MIN/MAX exactly. The floor is 2, not 1:
// `classify` groups on `0 < distance <= threshold`, and photographic pHashes
// always carry exactly 32 of their 64 bits, so every pairwise distance is
// even (0 of 86_400 measured distances were odd —
// docs/audits/visual-autoselect-feasibility.md §3c/§9). A threshold of 1
// therefore admits nothing: it switched the near-duplicate tier OFF while
// presenting itself as the strictest position. The mean-colour gate is a
// different predicate and keeps its own 0–100 range.
const NEAR_DUP_THRESHOLD_MIN = 2;
const NEAR_DUP_THRESHOLD_MAX = 20;

// Build-time English default for the helper rendered under both hash inputs
// (#823). The localized copy comes from `web.scan.threshold_parity_note`;
// this is the useT() fallback that serves before the catalog loads.
const THRESHOLD_PARITY_NOTE_EN =
  "Starts at 2: photo pHashes always differ by an even number of bits, so " +
  "an odd value usually matches the same files as the even one below it, " +
  "and 1 would match nothing at all. 2 is the strictest useful setting.";

// Build-time English defaults for the three Advanced-settings hover tooltips
// (copy audit SC3 — they were hardcoded `title=` attributes, so a zh_TW user
// got English tooltips). The localized copies live at web.scan.*_tooltip.
const PHASH_TOOLTIP_EN =
  "Perceptual hash Hamming distance between two images. A 64-bit pHash means " +
  "images can differ by at most this many bits before being flagged as " +
  "near-duplicates. Lower = stricter (fewer groups, less noise); higher = " +
  "more permissive (catches more slightly-edited pairs).";

const DHASH_TOOLTIP_EN =
  "A second, independent perceptual hash (gradient / brightness based) that " +
  "confirms a pHash near-duplicate. When two files' dHashes also differ by at " +
  "most this many bits the match is flagged high-confidence; otherwise " +
  "low-confidence. Grouping is unchanged either way — but a low-confidence " +
  "(pHash-only) near-duplicate is never auto-marked for delete by aggressive " +
  "auto-select. Lower = stricter confirmation.";

const COLOR_TOOLTIP_EN =
  "L2 distance between the average RGB color of two images. Read only when " +
  "dHash cannot vote on a pHash match: then images whose mean colors differ by " +
  "more than this value are excluded from grouping. When dHash agrees, colour " +
  "never splits a pair (a colour grade or an exposure step is the same " +
  "picture). 0 = disabled; higher = more permissive color gate.";

/**
 * Parse a threshold `<input type="number">`'s raw string value to an int
 * clamped to `[min, max]`. An empty or non-numeric value falls back to
 * `fallback` so the request built in `startScanNow` always carries a valid
 * int (never NaN) — the min/max attrs are a soft browser hint only, this is
 * the authoritative guard.
 */
function clampThresholdInput(
  raw: string,
  min: number,
  max: number,
  fallback: number
): number {
  const parsed = Number.parseInt(raw, 10);
  if (Number.isNaN(parsed)) return fallback;
  return Math.min(max, Math.max(min, parsed));
}

/**
 * The same clamp, rendered back as the string the input should DISPLAY.
 *
 * Used on blur so the field shows the value that would actually run (#823).
 * Deliberately not applied on every keystroke: clamping mid-type corrupts a
 * clear-and-retype (clearing would snap the field straight back to the
 * default, so the next digit appends onto it). Blur is the moment the user
 * has finished with the field, which is exactly when Qt's QSpinBox snaps too.
 */
function snapThresholdInput(
  raw: string,
  min: number,
  max: number,
  fallback: number
): string {
  return String(clampThresholdInput(raw, min, max, fallback));
}

/**
 * Map persisted `sources.list` (from GET /api/settings) into SourceEntry rows.
 *
 * Mirrors the Qt ScanDialog._load_from_settings malformed-entry guard: only
 * dict-shaped entries with a non-empty string `path` survive. The label is
 * derived from the basename (the web SourceRow needs a non-empty label for
 * `canStart`; the persisted shape carries only {path, recursive}, matching
 * what _save_to_settings writes). Recursive is taken from the explicit
 * persisted flag (web always writes it, so a user's unticked box stays
 * unticked). A MISSING flag falls back to true, the blankSource default and
 * Qt's resolve_source_entries default (`item.get("recursive", True)`) (#896).
 * A present non-boolean flag is also coerced to true — web-only: Qt passed
 * such a value through unchanged.
 */
function sourcesFromSettings(raw: unknown): SourceEntry[] {
  if (!Array.isArray(raw)) return [];
  const out: SourceEntry[] = [];
  for (const item of raw) {
    if (item === null || typeof item !== "object") continue;
    const path = (item as { path?: unknown }).path;
    if (typeof path !== "string" || path.trim() === "") continue;
    const recursive = (item as { recursive?: unknown }).recursive;
    out.push({
      id: nextId(),
      label: splitPath(path).name,
      path,
      recursive: typeof recursive === "boolean" ? recursive : true,
    });
  }
  return out;
}

// Which field the filesystem picker is currently editing.
type BrowseTarget = { kind: "source"; id: string } | { kind: "output" };

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export interface ScanDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function ScanDialog({ open, onOpenChange }: ScanDialogProps) {
  const t = useT();
  const scan = useAppStore((s) => s.scan);
  const startScan = useAppStore((s) => s.startScan);
  const cancelScan = useAppStore((s) => s.cancelScan);
  const loadManifest = useAppStore((s) => s.loadManifest);
  const resetScan = useAppStore((s) => s.resetScan);

  // Count of loaded-manifest rows carrying a staged (un-executed) decision.
  // A re-scan rebuilds the manifest from scratch and would discard these, so
  // Start Scan gates behind a confirm when this is > 0 (Qt s27 / #142 parity).
  const pendingDecisionCount = useAppStore((s) =>
    s.manifest.groups.reduce(
      (n, g) => n + g.items.filter((f) => f.user_decision !== "").length,
      0
    )
  );

  // ---------------------------------------------------------------------------
  // Form state — local to dialog (reset on each open)
  // ---------------------------------------------------------------------------

  const [sources, setSources] = useState<SourceEntry[]>(() => [blankSource()]);
  const [outputPath, setOutputPath] = useState("");

  // Advanced settings (collapsible). Auto-tune defaults ON (opt-out, #551
  // Phase 4); auto-select + its aggressive sub-option default OFF.
  const [autoSelect, setAutoSelect] = useState(false);
  const [aggressiveDelete, setAggressiveDelete] = useState(false);
  // PR-3 — the auto-select confirm threshold. Saved on change and loaded on
  // open, like the cloud opt-in; a late settings GET must not overwrite a pick.
  const [confirmBelow, setConfirmBelow] = useState<ConfirmBelow>("high");
  const confirmBelowTouched = useRef(false);
  // PR-4a — the auto-select rule toggles. Persisted on change and loaded on
  // open, like the threshold; a late settings GET must not overwrite a toggle.
  const [rules, setRules] = useState<RuleToggles>(DEFAULT_RULES);
  const rulesTouched = useRef(false);
  const onRulesChange = useCallback((next: RuleToggles) => {
    rulesTouched.current = true;
    setRules(next);
    void patchSettings({ "scan.auto_select.rules": next }).catch((err) => {
      console.warn("Failed to persist scan rules:", err);
    });
  }, []);
  const burstGrouping = useBurstGrouping();
  const { load: loadBurstGrouping, reset: resetBurstGrouping } = burstGrouping;
  const [autotuneReadKnee, setAutotuneReadKnee] = useState(true);
  // For one scan only: left on, every later scan would take hours for nothing.
  const [readEveryFile, setReadEveryFile] = useState(false);
  // Cloud-analysis opt-in (privacy policy) — default OFF. Persisted on change
  // and loaded on open; nothing reads it yet (no cloud call exists).
  const [cloudAnalysisOptIn, setCloudAnalysisOptIn] = useState(false);
  // Set once the user ticks the box in this open. A settings GET that resolves
  // late must not overwrite that click (it would show OFF while the PATCH has
  // already stored ON). Reset on every open, like the other pristine guards.
  const cloudOptInTouched = useRef(false);

  // Grouping-sensitivity thresholds (#736) — per-scan React state, NEVER
  // persisted (no patchSettings key; s23b_verify_settings.py pins the
  // absence of these keys from GET /api/settings). Qt reads its sliders at
  // scan-start only and never saves them; this mirrors that exactly.
  //
  // Held as the RAW typed string (not a pre-clamped number): clamping on
  // every keystroke would corrupt a clear-and-retype (clearing snaps the
  // field back to the default immediately, so the next digit appends onto
  // that default instead of starting fresh). The int coercion + range clamp
  // (clampThresholdInput) is applied once, at request-build time in
  // startScanNow, which is also where the spec's "empty/NaN falls back to
  // the default" guarantee actually needs to hold.
  const [phashThresholdInput, setPhashThresholdInput] = useState(
    String(DEFAULT_PHASH_THRESHOLD)
  );
  const [dhashThresholdInput, setDhashThresholdInput] = useState(
    String(DEFAULT_DHASH_THRESHOLD)
  );
  const [meanColorThresholdInput, setMeanColorThresholdInput] = useState(
    String(DEFAULT_MEAN_COLOR_THRESHOLD)
  );

  // Filesystem picker target (null = picker closed).
  const [browseTarget, setBrowseTarget] = useState<BrowseTarget | null>(null);

  // Re-scan confirmation gate — open once Start Scan is clicked while pending
  // decisions exist. A nested modal layer over this dialog (same treatment as
  // the FsBrowser picker below: the onInteractOutside/onEscapeKeyDown guards
  // keep this dialog open while the confirm is up).
  const [rescanConfirmOpen, setRescanConfirmOpen] = useState(false);

  // Load persisted sources/output when the dialog opens fresh (not mid-scan).
  //
  // Mirrors Qt ScanDialog._load_from_settings: the source list + output path
  // persist across launches (#678-E / s23a/s23b). We set a blank row + empty
  // output SYNCHRONOUSLY first (the pre-persistence behaviour), then async-load
  // from GET /api/settings. The async override fills ONLY a still-PRISTINE
  // dialog (one blank row / empty output): if the user — or a test driver —
  // started editing while the fetch was in flight, their input is kept. This
  // makes load-on-open race-safe BY DESIGN: neither an empty NOR a late
  // non-empty settings response can clobber in-progress edits (e.g. a scenario
  // that reopens the dialog after a Start Scan persisted a prior source list).
  // The auto-select checkboxes AND the grouping-sensitivity thresholds (#736)
  // are NOT persisted (s23b pins thresholds-not-persisted) — they reset to
  // defaults each open. EXCEPTION: the auto-tune-read-knee preference (#743) IS
  // persisted — the default set below is overridden by the saved value in the
  // async load, and it's written back on Start.
  useEffect(() => {
    if (!(open && scan.status === "idle")) return;
    let cancelled = false;
    setSources([blankSource()]);
    setOutputPath("");
    setBrowseTarget(null);
    setAutoSelect(false);
    setAggressiveDelete(false);
    setConfirmBelow("high");
    confirmBelowTouched.current = false;
    setRules(DEFAULT_RULES);
    rulesTouched.current = false;
    resetBurstGrouping();
    setAutotuneReadKnee(true);
    setCloudAnalysisOptIn(false);
    cloudOptInTouched.current = false;
    setPhashThresholdInput(String(DEFAULT_PHASH_THRESHOLD));
    setDhashThresholdInput(String(DEFAULT_DHASH_THRESHOLD));
    setMeanColorThresholdInput(String(DEFAULT_MEAN_COLOR_THRESHOLD));
    void getSettings()
      .then((settings) => {
        if (cancelled) return;
        const loaded = sourcesFromSettings(settings["sources.list"]);
        if (loaded.length > 0) {
          setSources((prev) =>
            prev.length === 1 && prev[0].path === "" && prev[0].label === ""
              ? loaded
              : prev
          );
        }
        const out = settings["sources.output"];
        if (typeof out === "string" && out !== "") {
          setOutputPath((prev) => (prev === "" ? out : prev));
        }
        // Auto-tune-read-knee preference persists (#743): override the default
        // with the saved value when present (unlike the reset-to-default
        // auto-select checkboxes above).
        const knee = settings["ui.scan_dialog.autotune_read_knee"];
        if (typeof knee === "boolean") {
          setAutotuneReadKnee(knee);
        }
        // Cloud-analysis opt-in: only a strict boolean is honoured; unset or
        // any other stored value leaves it OFF.
        const cloud = settings["scan.cloud_analysis_opt_in"];
        if (typeof cloud === "boolean" && !cloudOptInTouched.current) {
          setCloudAnalysisOptIn(cloud);
        }
        // PR-3 — only "high" or "medium" is honoured; anything else stays "high".
        const below = settings["scan.auto_select.confirm_below"];
        if (
          (below === "high" || below === "medium") &&
          !confirmBelowTouched.current
        ) {
          setConfirmBelow(below);
        }
        if (!rulesTouched.current) {
          setRules(rulesFromSettings(settings["scan.auto_select.rules"]));
        }
        loadBurstGrouping(settings["scan.burst_grouping"]);
      })
      .catch(() => {
        // Settings unreadable → keep the blank-row fallback (no trace needed;
        // the dialog is fully usable, the user just re-enters sources).
      });
    return () => {
      cancelled = true;
    };
  }, [open, scan.status, loadBurstGrouping, resetBurstGrouping]);

  // ---------------------------------------------------------------------------
  // Transition: scan finished → load manifest (if output path present) + close dialog
  //
  // completed_empty sets status="finished" but leaves outputPath=null.
  // #896 — an OPEN dialog then stays open with the no-files message and Start
  // Scan available (Qt `_on_completed_empty` parity), so the user can fix the
  // sources and retry; it used to close here, leaving only "Ready" behind.
  // Closing it goes through handleOpenChange, which resets the scan. Only a
  // real output path loads a manifest.
  // ---------------------------------------------------------------------------

  const isEmptyResult = scan.status === "finished" && scan.outputPath === null;

  useEffect(() => {
    if (scan.status === "finished") {
      if (scan.outputPath === null && open) return;
      if (scan.outputPath !== null) {
        // Post-scan auto-load. When the user enabled "Auto select after scan",
        // select + scroll to the auto-selected KEEP keepers (Qt #239 parity).
        // autoSelect is frozen during a run (the checkbox is disabled while
        // running), so its value here is the one the scan actually used.
        void loadManifest(scan.outputPath, { selectKeepers: autoSelect });
      }
      onOpenChange(false);
      // #661 Bug 2: without this, scan.status stays "finished" forever, so the
      // load-from-settings effect's `status === "idle"` gate (above) never
      // re-arms on the next open and the dialog shows stale sources.
      resetScan();
    }
  }, [scan.status, scan.outputPath, open, autoSelect, loadManifest, onOpenChange, resetScan]);

  // Transition: cancelled → close dialog cleanly
  useEffect(() => {
    if (scan.status === "cancelled") {
      onOpenChange(false);
      // #661 Bug 2 (same root cause as the finished branch above): reset so
      // reopening the dialog re-arms the idle-gated settings load instead of
      // showing stale sources.
      resetScan();
    }
  }, [scan.status, onOpenChange, resetScan]);

  // ---------------------------------------------------------------------------
  // Source list actions
  // ---------------------------------------------------------------------------

  const handleAddSource = useCallback(() => {
    setSources((prev) => [...prev, blankSource()]);
  }, []);

  const handleSourceChange = useCallback((updated: SourceEntry) => {
    setSources((prev) => prev.map((s) => (s.id === updated.id ? updated : s)));
  }, []);

  const handleSourceRemove = useCallback((id: string) => {
    setSources((prev) => prev.filter((s) => s.id !== id));
  }, []);

  // ---------------------------------------------------------------------------
  // Filesystem picker
  // ---------------------------------------------------------------------------

  const handleBrowseSource = useCallback((id: string) => {
    setBrowseTarget({ kind: "source", id });
  }, []);

  const handleBrowseConfirm = useCallback(
    (picked: string) => {
      if (browseTarget === null) return;
      if (browseTarget.kind === "output") {
        setOutputPath(picked);
      } else {
        const id = browseTarget.id;
        setSources((prev) =>
          prev.map((s) => (s.id === id ? { ...s, path: picked } : s))
        );
      }
    },
    [browseTarget]
  );

  // Derive the picker config from the current target.
  const browseSource =
    browseTarget?.kind === "source"
      ? sources.find((s) => s.id === browseTarget.id)
      : undefined;
  const outputSplit = splitPath(outputPath);

  // ---------------------------------------------------------------------------
  // Start scan
  // ---------------------------------------------------------------------------

  const isRunning = scan.status === "running";

  // #740 — receiver-side ETA, gated by the Qt #424 min-samples rule: don't
  // show a number until the current stage has been running ≥5s (throughput
  // needs time to settle) AND the stage has a known total (indeterminate
  // stages — CLASSIFY/SCORE/WRITE — have nothing to estimate "remaining"
  // against). `scan.stageStartedAt` is stamped on stage TRANSITIONS only
  // (useAppStore.ts), so a fresh stage always restarts the gate's clock —
  // otherwise the prior stage's settled throughput would leak into the new
  // stage's first estimate.
  const scanEta =
    isRunning &&
    scan.stageStartedAt !== null &&
    isEtaReady((Date.now() - scan.stageStartedAt) / 1000, scan.total)
      ? formatEta(Math.max(0, scan.total - scan.completed), scan.filesPerSec)
      : null;

  const canStart =
    !isRunning &&
    outputPath.trim() !== "" &&
    sources.some((s) => s.label.trim() !== "" && s.path.trim() !== "");

  // The actual scan kickoff: validate, build the request, persist sources for
  // the next launch, fire startScan. Reached directly when there are no
  // pending decisions, or via the rescan-confirm "Discard & Rescan" verdict.
  const startScanNow = useCallback(() => {
    const validSources = sources.filter(
      (s) => s.label.trim() !== "" && s.path.trim() !== ""
    );
    if (validSources.length === 0 || outputPath.trim() === "") return;

    const sourcesMap: Record<string, string> = {};
    const recursiveMap: Record<string, boolean> = {};
    for (const s of validSources) {
      sourcesMap[s.label.trim()] = s.path.trim();
      recursiveMap[s.label.trim()] = s.recursive;
    }

    // Coerce the raw threshold inputs to valid ints exactly once, here at
    // request-build time (empty/NaN falls back to the Qt default).
    const phashThreshold = clampThresholdInput(
      phashThresholdInput,
      NEAR_DUP_THRESHOLD_MIN,
      NEAR_DUP_THRESHOLD_MAX,
      DEFAULT_PHASH_THRESHOLD
    );
    const dhashThreshold = clampThresholdInput(
      dhashThresholdInput,
      NEAR_DUP_THRESHOLD_MIN,
      NEAR_DUP_THRESHOLD_MAX,
      DEFAULT_DHASH_THRESHOLD
    );
    const meanColorThreshold = clampThresholdInput(
      meanColorThresholdInput,
      0,
      100,
      DEFAULT_MEAN_COLOR_THRESHOLD
    );

    // Snap the DISPLAYED values to what is actually about to run (#823).
    // The `min` attribute only makes the browser set `rangeUnderflow`; it
    // never corrects the field, so typing 1 used to leave "1" on screen while
    // the request carried 2 — the scan dialog quietly disagreeing with itself
    // about the very setting this ticket exists to stop it lying about. Qt's
    // QSpinBox snaps the shown value, so this is also what keeps the two
    // clients honest in the same way. Purely presentational: `req` below is
    // built from the clamped locals either way.
    setPhashThresholdInput(String(phashThreshold));
    setDhashThresholdInput(String(dhashThreshold));

    const req: WebScanRequest = {
      sources: sourcesMap,
      output_path: outputPath.trim(),
      recursive_map: recursiveMap,
      auto_select_enabled: autoSelect,
      // Aggressive only takes effect under auto-select; never send it alone.
      auto_select_aggressive_delete: autoSelect && aggressiveDelete,
      auto_select_confirm_below: confirmBelow,
      auto_select_rules: rules,
      burst_grouping: burstGrouping.value,
      autotune_read_knee: autotuneReadKnee,
      read_every_file: readEveryFile,
      // Grouping-sensitivity thresholds (#736) — per-scan only, see the
      // useState declarations above. NEVER added to the patchSettings call
      // below (that would break s23b_verify_settings.py's FORBIDDEN_KEYS
      // assertion that GET /api/settings never carries these keys).
      threshold: phashThreshold,
      dhash_threshold: dhashThreshold,
      mean_color_threshold: meanColorThreshold,
    };

    // Persist the source list + output for the next launch (#678-E /
    // s23a/s23b), mirroring Qt ScanDialog._save_to_settings (called from
    // _start_scan). Fire-and-forget and non-fatal: a settings-save failure
    // must never block the scan — same posture as the desktop's swallowed
    // OSError and the locale-persist console.warn.
    void patchSettings({
      "sources.list": validSources.map((s) => ({
        path: s.path.trim(),
        recursive: s.recursive,
      })),
      "sources.output": outputPath.trim(),
      // Persist the auto-tune-read-knee preference (#743) — a per-user setting
      // (unlike the auto-select checkboxes + grouping thresholds, which stay
      // per-scan). Mirrors Qt, which saves this toggle across launches.
      "ui.scan_dialog.autotune_read_knee": autotuneReadKnee,
    }).catch((err) => {
      console.warn("Failed to persist scan sources; not saved for next launch:", err);
    });

    void startScan(req);
  }, [
    sources,
    outputPath,
    autoSelect,
    aggressiveDelete,
    confirmBelow,
    rules,
    burstGrouping.value,
    autotuneReadKnee,
    readEveryFile,
    phashThresholdInput,
    dhashThresholdInput,
    meanColorThresholdInput,
    startScan,
  ]);

  // Start Scan click. When the loaded manifest still has pending decisions, a
  // re-scan would discard them — gate behind a confirm (Qt s27 / #142). With
  // no pending decisions, start immediately (the default path every other
  // scan scenario exercises, so they prove the gate doesn't fire spuriously).
  const handleStart = useCallback(() => {
    if (pendingDecisionCount > 0) {
      setRescanConfirmOpen(true);
      return;
    }
    startScanNow();
  }, [pendingDecisionCount, startScanNow]);

  const handleRescanConfirm = useCallback(() => {
    setRescanConfirmOpen(false);
    startScanNow();
  }, [startScanNow]);

  const handleRescanCancel = useCallback(() => {
    setRescanConfirmOpen(false);
  }, []);

  // ---------------------------------------------------------------------------
  // Cancel
  // ---------------------------------------------------------------------------

  const handleCancel = useCallback(() => {
    void cancelScan();
  }, [cancelScan]);

  // ---------------------------------------------------------------------------
  // Error display (real error, not a cancel)
  // ---------------------------------------------------------------------------

  const showError = scan.status === "failed" && scan.error !== null;

  // ---------------------------------------------------------------------------
  // Close handler — prevent close while running
  // ---------------------------------------------------------------------------

  const handleOpenChange = useCallback(
    (nextOpen: boolean) => {
      // Don't close while a scan is running (user must cancel first)
      if (!nextOpen && isRunning) return;
      if (!nextOpen) {
        // Clean up error state so the form is fresh next open.
        resetScan();
      }
      onOpenChange(nextOpen);
    },
    [isRunning, resetScan, onOpenChange]
  );

  // ---------------------------------------------------------------------------
  // Render
  // ---------------------------------------------------------------------------

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent
        data-testid={SCAN_DIALOG}
        // The shared DialogContent is a fixed, vertically-centred box with no
        // height cap, so it simply grows off both edges of the viewport. With
        // Advanced settings expanded this dialog was already 807px tall in an
        // 800px window — Start Scan sat 20px from the bottom edge — so the two
        // #823 helper lines pushed the button off-screen entirely and the live
        // s17 run could no longer click it ("element is outside of the
        // viewport"). Cap the height here and let the body scroll. Scoped to
        // this dialog rather than the shared ui/dialog.tsx: this is the only
        // surface tall enough to need it, and every other dialog keeps the
        // unchanged centred behaviour.
        className="max-w-xl max-h-[90vh] overflow-y-auto"
        // Prevent Radix from closing on overlay click while running, or
        // while the filesystem picker is open over this dialog (the picker
        // is a nested layer — a click inside it must not dismiss the scan
        // dialog underneath).
        onInteractOutside={(e) => {
          if (isRunning || browseTarget !== null || rescanConfirmOpen)
            e.preventDefault();
        }}
        onEscapeKeyDown={(e) => {
          if (isRunning || browseTarget !== null || rescanConfirmOpen)
            e.preventDefault();
        }}
      >
        <DialogHeader>
          <DialogTitle>{t("web.scan.title", "Scan Sources")}</DialogTitle>
        </DialogHeader>

        {/* Source list */}
        <div className="mt-4 flex flex-col gap-1">
          <label className="text-sm font-medium text-ink">
            {t("web.scan.source_list_header", "Sources")}
          </label>
          <div
            data-testid={SCAN_SOURCE_LIST}
            className="flex flex-col divide-y divide-hairline-soft rounded border border-hairline p-2"
            role="list"
            aria-label={t("web.scan.source_list_aria", "Scan source list")}
          >
            {/* DISPLAY-ONLY alphabetical sort (case-insensitive, by path).
                Sorts a copy of {entry, idx} pairs for rendering only — the
                underlying `sources` array (and therefore sourcesMap /
                recursiveMap built in startScanNow, and each row's testid
                `idx`) stays bound to the ORIGINAL insertion order, because
                dedup infers keeper source_priority from first-seen order
                (scanner/dedup.py). Mirrors the Qt folder-list display sort. */}
            {sources
              .map((entry, idx) => ({ entry, idx }))
              .sort((a, b) =>
                a.entry.path.localeCompare(b.entry.path, undefined, {
                  sensitivity: "base",
                })
              )
              .map(({ entry, idx }) => (
                <div key={entry.id} role="listitem">
                  <SourceRow
                    entry={entry}
                    idx={idx}
                    disabled={isRunning}
                    onChange={handleSourceChange}
                    onRemove={handleSourceRemove}
                    onBrowse={handleBrowseSource}
                  />
                </div>
              ))}
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            data-testid={SCAN_ADD_SOURCE}
            disabled={isRunning}
            onClick={handleAddSource}
            className="mt-1 self-start"
          >
            {t("web.scan.add_source", "+ Add source")}
          </Button>
        </div>

        {/* Output path */}
        <div className="mt-4 flex flex-col gap-1">
          <label
            htmlFor="scan-output-path-input"
            className="text-sm font-medium text-ink"
          >
            {t("web.scan.output_label", "Output path")}
          </label>
          <div className="flex items-center gap-2">
            <input
              id="scan-output-path-input"
              type="text"
              data-testid={SCAN_OUTPUT_PATH}
              placeholder={t("web.scan.output_placeholder", "e.g. C:/output/scan.db")}
              value={outputPath}
              disabled={isRunning}
              onChange={(e) => setOutputPath(e.target.value)}
              className="flex-1 rounded border border-hairline-input px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-warm disabled:opacity-50"
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              data-testid={SCAN_OUTPUT_BROWSE}
              disabled={isRunning}
              onClick={() => setBrowseTarget({ kind: "output" })}
              className="shrink-0"
            >
              {t("web.scan.browse", "Browse…")}
            </Button>
          </div>
        </div>

        {/* Advanced settings (collapsible) */}
        <details className="mt-4 rounded border border-hairline p-2">
          <summary
            data-testid={SCAN_ADVANCED}
            className="cursor-pointer select-none text-sm font-medium text-ink"
          >
            {t("web.scan.advanced_settings_label", "Advanced settings")}
          </summary>
          <div className="mt-3 flex flex-col gap-2 pl-1">
            {/* Auto-tune reader concurrency — default ON (opt-out, #551 Phase 4) */}
            <label className="flex items-center gap-2 text-sm select-none">
              <Checkbox
                checked={autotuneReadKnee}
                disabled={isRunning}
                onCheckedChange={(checked) =>
                  setAutotuneReadKnee(checked === true)
                }
                data-testid={SCAN_AUTOTUNE}
                aria-label={t(
                  "web.scan.autotune_read_knee_label",
                  "Auto-tune reader concurrency (experimental)"
                )}
              />
              <span className="text-ink">
                {t(
                  "web.scan.autotune_read_knee_label",
                  "Auto-tune reader concurrency (experimental)"
                )}
              </span>
            </label>

            <label className="flex items-start gap-2 text-sm select-none">
              <Checkbox
                checked={readEveryFile}
                disabled={isRunning}
                onCheckedChange={(checked) => setReadEveryFile(checked === true)}
                data-testid={SCAN_READ_EVERY_FILE}
                aria-label={t("web.scan.read_every_file_label", "Read every file again")}
                className="mt-0.5"
              />
              <span className="flex flex-col text-ink">
                {t("web.scan.read_every_file_label", "Read every file again")}
                <span className="text-xs text-ink-muted">
                  {t(
                    "web.scan.read_every_file_desc",
                    "A scan reads only new and changed files, which is much faster. Tick this when a result looks wrong."
                  )}
                </span>
              </span>
            </label>

            {/* Auto select after scan — default OFF */}
            <label className="flex items-center gap-2 text-sm select-none">
              <Checkbox
                checked={autoSelect}
                disabled={isRunning}
                onCheckedChange={(checked) => {
                  const on = checked === true;
                  setAutoSelect(on);
                  // Disabling the parent also clears the sub-option so a
                  // stale-true never reaches the scan request.
                  if (!on) setAggressiveDelete(false);
                }}
                data-testid={SCAN_AUTO_SELECT}
                aria-label={t("web.scan.auto_select_label", "Auto select after scan")}
              />
              <span className="text-ink">
                {t("web.scan.auto_select_label", "Auto select after scan")}
              </span>
            </label>

            {/* Aggressive sub-option — indented; enabled only when auto-select on */}
            <label className="flex items-center gap-2 pl-6 text-sm select-none">
              <Checkbox
                checked={aggressiveDelete}
                disabled={isRunning || !autoSelect}
                onCheckedChange={(checked) =>
                  setAggressiveDelete(checked === true)
                }
                data-testid={SCAN_AGGRESSIVE_DELETE}
                aria-label={t(
                  "web.scan.auto_select_aggressive_label",
                  "Also mark all other files for delete"
                )}
              />
              <span className={autoSelect ? "text-ink" : "text-ink-muted"}>
                {t(
                  "web.scan.auto_select_aggressive_label",
                  "Also mark all other files for delete"
                )}
              </span>
            </label>

            {/* PR-3 — the confirm threshold. Native select, saved on change.
                Under "high" auto-select stamps no keeper in a near-dup group. */}
            <div className="flex flex-col gap-1 text-sm">
              <label className="flex items-center gap-2 select-none">
                <span className="text-ink">
                  {t(
                    "web.scan.confirm_below_label",
                    "Ask me to confirm when confidence is below"
                  )}
                </span>
                <select
                  value={confirmBelow}
                  disabled={isRunning}
                  onChange={(e) => {
                    const v: ConfirmBelow =
                      e.target.value === "medium" ? "medium" : "high";
                    confirmBelowTouched.current = true;
                    setConfirmBelow(v);
                    void patchSettings({
                      "scan.auto_select.confirm_below": v,
                    }).catch((err) => {
                      console.warn("Failed to persist confirm threshold:", err);
                    });
                  }}
                  data-testid={SCAN_CONFIRM_BELOW}
                  className="rounded border border-ink-hairline bg-transparent px-1"
                >
                  <option value="high">
                    {t(
                      "web.scan.confirm_below_high",
                      "High — confirm every near-duplicate"
                    )}
                  </option>
                  <option value="medium">
                    {t(
                      "web.scan.confirm_below_medium",
                      "Medium — confirm only low-confidence matches"
                    )}
                  </option>
                </select>
              </label>
              <p className="text-xs text-ink-muted">
                {t(
                  "web.scan.confirm_below_help",
                  "In a group below this level auto-select stamps no keeper and never marks a row below it for delete; those groups appear under Needs your look when something in them is open."
                )}
              </p>
            </div>

            <BurstGroupingField state={burstGrouping} disabled={isRunning} />

            <ScanRulesBlock
              rules={rules}
              disabled={isRunning}
              aggressiveOn={autoSelect && aggressiveDelete}
              onChange={onRulesChange}
            />

            {/* Cloud analysis opt-in — default OFF. Persists on change via
                /api/settings. Setting only: no feature reads it yet. */}
            <div className="flex flex-col gap-1">
              <label className="flex items-center gap-2 text-sm select-none">
                <Checkbox
                  checked={cloudAnalysisOptIn}
                  disabled={isRunning}
                  onCheckedChange={(checked) => {
                    const on = checked === true;
                    cloudOptInTouched.current = true;
                    setCloudAnalysisOptIn(on);
                    void patchSettings({ "scan.cloud_analysis_opt_in": on }).catch(
                      (err) => {
                        console.warn("Failed to persist cloud analysis opt-in:", err);
                      }
                    );
                  }}
                  data-testid={SCAN_CLOUD_ANALYSIS_OPT_IN}
                  aria-label={t(
                    "web.scan.cloud_analysis_opt_in_label",
                    "Allow cloud analysis of thumbnails (experimental)"
                  )}
                />
                <span className="text-ink">
                  {t(
                    "web.scan.cloud_analysis_opt_in_label",
                    "Allow cloud analysis of thumbnails (experimental)"
                  )}
                </span>
              </label>
              <p className="pl-6 text-xs text-ink-muted">
                {t(
                  "web.scan.cloud_analysis_opt_in_help",
                  "When on, 1024-pixel thumbnails with EXIF removed are sent to a cloud model to help pick the keeper. Your media leaves this computer. Off by default; nothing is sent while this is off, and no cloud feature runs without it."
                )}
              </p>
            </div>

            {/* Grouping sensitivity — pHash/dHash/mean-color thresholds
                (#736). Number inputs (the spinbox half of Qt's slider+
                spinbox pair) rather than a range slider — deterministically
                testable, unlike a slider (s71 lesson). Per-scan only: see
                the useState + startScanNow wiring above. */}
            <div className="mt-1 flex flex-col gap-3 border-t border-hairline-soft pt-3">
              <span className="text-sm font-medium text-ink">
                {t("web.scan.grouping_sensitivity_label", "Grouping sensitivity")}
              </span>

              <div className="flex flex-col gap-1">
                <label
                  htmlFor="scan-phash-threshold-input"
                  className="text-sm text-ink"
                >
                  {t(
                    "web.scan.phash_label",
                    "pHash Similarity Threshold (default: 10, range: 2–20)"
                  )}
                </label>
                <input
                  id="scan-phash-threshold-input"
                  type="number"
                  min={NEAR_DUP_THRESHOLD_MIN}
                  max={NEAR_DUP_THRESHOLD_MAX}
                  data-testid={SCAN_PHASH_THRESHOLD}
                  value={phashThresholdInput}
                  disabled={isRunning}
                  onChange={(e) => setPhashThresholdInput(e.target.value)}
                  onBlur={() =>
                    setPhashThresholdInput((raw) =>
                      snapThresholdInput(
                        raw,
                        NEAR_DUP_THRESHOLD_MIN,
                        NEAR_DUP_THRESHOLD_MAX,
                        DEFAULT_PHASH_THRESHOLD
                      )
                    )
                  }
                  className="w-24 rounded border border-hairline-input px-2 py-1 text-sm focus:outline-none focus:ring-2 focus:ring-warm disabled:opacity-50"
                />
                <p
                  className="text-xs text-ink-muted"
                  title={t("web.scan.phash_tooltip", PHASH_TOOLTIP_EN)}
                >
                  {t(
                    "web.scan.phash_desc",
                    "How many bits two 64-bit pHashes may differ before grouping. Lower = stricter."
                  )}
                </p>
                <p
                  className="text-xs text-ink-muted"
                  data-testid={SCAN_PHASH_PARITY_NOTE}
                >
                  {t("web.scan.threshold_parity_note", THRESHOLD_PARITY_NOTE_EN)}
                </p>
              </div>

              <div className="flex flex-col gap-1">
                <label
                  htmlFor="scan-dhash-threshold-input"
                  className="text-sm text-ink"
                >
                  {t(
                    "web.scan.dhash_label",
                    "dHash Confidence Threshold (default: 10, range: 2–20)"
                  )}
                </label>
                <input
                  id="scan-dhash-threshold-input"
                  type="number"
                  min={NEAR_DUP_THRESHOLD_MIN}
                  max={NEAR_DUP_THRESHOLD_MAX}
                  data-testid={SCAN_DHASH_THRESHOLD}
                  value={dhashThresholdInput}
                  disabled={isRunning}
                  onChange={(e) => setDhashThresholdInput(e.target.value)}
                  onBlur={() =>
                    setDhashThresholdInput((raw) =>
                      snapThresholdInput(
                        raw,
                        NEAR_DUP_THRESHOLD_MIN,
                        NEAR_DUP_THRESHOLD_MAX,
                        DEFAULT_DHASH_THRESHOLD
                      )
                    )
                  }
                  className="w-24 rounded border border-hairline-input px-2 py-1 text-sm focus:outline-none focus:ring-2 focus:ring-warm disabled:opacity-50"
                />
                <p
                  className="text-xs text-ink-muted"
                  title={t("web.scan.dhash_tooltip", DHASH_TOOLTIP_EN)}
                >
                  {t(
                    "web.scan.dhash_desc",
                    "Second hash that confirms a pHash match. Lower = stricter confirmation."
                  )}
                </p>
                <p
                  className="text-xs text-ink-muted"
                  data-testid={SCAN_DHASH_PARITY_NOTE}
                >
                  {t("web.scan.threshold_parity_note", THRESHOLD_PARITY_NOTE_EN)}
                </p>
              </div>

              <div className="flex flex-col gap-1">
                <label
                  htmlFor="scan-color-threshold-input"
                  className="text-sm text-ink"
                >
                  {t("web.scan.color_label", "Mean Color Gate (default: 30, range: 0–100)")}
                </label>
                <input
                  id="scan-color-threshold-input"
                  type="number"
                  min={0}
                  max={100}
                  data-testid={SCAN_COLOR_THRESHOLD}
                  value={meanColorThresholdInput}
                  disabled={isRunning}
                  onChange={(e) => setMeanColorThresholdInput(e.target.value)}
                  className="w-24 rounded border border-hairline-input px-2 py-1 text-sm focus:outline-none focus:ring-2 focus:ring-warm disabled:opacity-50"
                />
                <p
                  className="text-xs text-ink-muted"
                  title={t("web.scan.color_tooltip", COLOR_TOOLTIP_EN)}
                >
                  {t(
                    "web.scan.color_desc",
                    "Reject a pHash match when average colours differ by more than this (L2). 0 = off."
                  )}
                </p>
              </div>
            </div>
          </div>
        </details>

        {/* Error message */}
        {showError && (
          <p role="alert" className="mt-2 text-sm text-danger-warm">
            {t("web.scan.error_prefix", "Error: {error}", { error: scan.error ?? "" })}
          </p>
        )}

        {/* #896 — empty result: the dialog stays open with this message */}
        {isEmptyResult && (
          <p
            role="status"
            data-testid={SCAN_EMPTY_MESSAGE}
            className="mt-2 text-sm text-ink"
          >
            {t("web.scan.empty_result", "No media files found — nothing to scan.")}
          </p>
        )}

        {/* Running state: progress / log / cancel */}
        {isRunning && (
          <ScanProgress
            stageName={scan.stageName}
            completed={scan.completed}
            total={scan.total}
            filesPerSec={scan.filesPerSec}
            eta={scanEta}
            log={scan.log}
            onCancel={handleCancel}
          />
        )}

        {/* Footer: Start button (hidden while running) */}
        {!isRunning && (
          <div className="mt-4 flex justify-end">
            <Button
              type="button"
              data-testid={SCAN_START_BUTTON}
              disabled={!canStart}
              onClick={handleStart}
            >
              {t("web.scan.start_button", "Start Scan")}
            </Button>
          </div>
        )}

        {/* Filesystem picker (folder for sources, save for output) */}
        <FsBrowser
          open={browseTarget !== null}
          mode={browseTarget?.kind === "output" ? "save" : "directory"}
          title={
            browseTarget?.kind === "output"
              ? t("web.browse.title_output", "Save manifest as")
              : t("web.browse.title_source", "Select source folder")
          }
          initialPath={
            browseTarget?.kind === "output"
              ? outputSplit.dir
              : browseSource?.path.trim() || undefined
          }
          defaultFilename={
            browseTarget?.kind === "output"
              ? outputSplit.name || DEFAULT_OUTPUT_NAME
              : undefined
          }
          onConfirm={handleBrowseConfirm}
          onOpenChange={(o) => {
            if (!o) setBrowseTarget(null);
          }}
        />

        {/* Re-scan confirmation — nested over this dialog. Cancel keeps the
            pending decisions and leaves this dialog open (the guards above
            stop the nested-modal interact-outside from closing it); Discard &
            Rescan proceeds with the scan, which rebuilds the manifest. */}
        <RescanConfirmDialog
          open={rescanConfirmOpen}
          pendingCount={pendingDecisionCount}
          onConfirm={handleRescanConfirm}
          onCancel={handleRescanCancel}
        />
      </DialogContent>
    </Dialog>
  );
}
