// API boundary types mirroring the photo-manager backend contract.
// Keep in sync with app/web/models.py and app/web/routes/*.py.

// ---------------------------------------------------------------------------
// Core data shapes
// ---------------------------------------------------------------------------

export type SimilarityKind = "percent" | "ref" | "passenger" | "near_dup" | "none";

export interface Similarity {
  kind: SimilarityKind;
  percent: number | null;
}

export interface FileRow {
  file_path: string;
  basename: string;
  folder: string;
  action: string;
  user_decision: "" | "delete" | "ignore";
  is_locked: boolean;
  is_ref_winner: boolean;
  similarity: Similarity;
  score: number | null;
  file_size_bytes: number;
  pixel_width: number | null;
  pixel_height: number | null;
  shot_date: string | null;
  creation_date: string | null;
  phash: string | null;
  hamming_distance: number | null;
  thumbnail_url: string;
  /** Added V1 video-playback: "image" for photos, "video" for video files. */
  media_type?: "image" | "video";
  /**
   * #680 — per-dimension scoring signals: the raw inputs behind `score`.
   * Nullability mirrors the manifest columns: `exif_tag_count` is nullable
   * (null = the extended exiftool census pass did not run for this file,
   * which is NOT the same as 0 tags), while `gps_present` / `xmp_derived`
   * are NOT NULL in SQLite and always arrive as booleans. Optional here
   * because a manifest payload from a pre-#680 backend omits them entirely.
   * Populated by extraction, so a row with `score: null` still carries them.
   */
  exif_tag_count?: number | null;
  gps_present?: boolean;
  xmp_derived?: boolean;
  /**
   * #1047 — why the row is grouped: the classifier's reason string ("" or
   * "unique" for an ungrouped row, "near-duplicate (hamming=N)" for a
   * near-duplicate, a burst phrase for a same-moment stack). Optional because
   * a pre-#1047 backend omits it.
   */
  reason?: string;
  /** #1047 — how sure the classifier is: "high", "low", or null (not a
   *  duplicate / pre-#517 manifest). Optional for the same reason. */
  match_confidence?: "high" | "low" | null;
  /** #1047 — true for a burst stack member the user should keep whole. The
   *  server derives it from the scanner's burst prefix; the client never
   *  parses `reason` for it. */
  keep_all?: boolean;
  /** GROUPING 20 — true for a picture that only a burst brought into the group:
   *  not the same picture as the Ref. All its copies carry it. Server-derived. */
  burst_joined?: boolean;
  /** True when this file has the same bytes as the group's Ref. The `EXACT`
   *  action does not say it: it also covers another file with the same picture. */
  same_file_as_ref?: boolean;
  /** PR-3 — the threshold level: "high" (EXACT / high match), "medium"
   *  (REVIEW_DUPLICATE: pixels differ), "low", or null (unrated, ignored). The
   *  server computes it; the client never derives it from an English prefix. */
  confidence_level?: "high" | "medium" | "low" | null;
  /** What "Keep best" does with this file; null: it leaves the file alone. */
  suggestion?: "keep" | "delete" | null;
  /** The same value on a still and a clip of one Live Photo capture, only when
   *  the group holds both. */
  live_capture?: string | null;
  /** A clip: a photo of it in its folder was skipped. It is in no list any more, but it
   *  stays on the disk. */
  photo_skipped?: boolean;
}

/** PR-3 — the auto-select confirm threshold: a group with a row below it needs
 *  a look and gets no keeper stamp. */
export type ConfirmBelow = "high" | "medium";

/** GROUPING 20 — how a new list opens, with its bursts or without (`scan.burst_grouping`). */
export type BurstGrouping = "camera_run" | "content";

/** PR-4a — the auto-select rule ids, and one on/off flag per id. */
export type RuleId = "B3" | "B4" | "B5" | "B6" | "B7" | "B8";
export type RuleToggles = Record<RuleId, boolean>;

export interface Group {
  group_number: number;
  member_count: number;
  items: FileRow[];
  /** The user has decided this group (Keep best, Keep all, Done as marked). */
  handled?: boolean;
  /** How unsure the app is about what is still open in the group; null: nothing is. */
  question?: "low" | "medium" | null;
  /** Nothing stays open once the user takes the suggestion, and something is open now. */
  suggestion_settles?: boolean;
  /** At least two of the files that stay were taken at different moments. */
  other_moments?: boolean;
  /** Not from the server: the window has changed which files are in the group, so what
   *  "Keep best" would do is not known until the list is read (lib/patchGroups.ts). */
  isSuggestionOld?: boolean;
}

export interface ManifestResponse {
  manifest_path: string;
  groups: Group[];
  /** The way of grouping in use (infrastructure/list_settings.py). */
  grouping?: string;
  total_groups: number;
  total_files: number;
  /** PR-3 — the saved confirm threshold; absent on a pre-PR-3 backend. */
  confirm_below?: ConfirmBelow;
}

/** What another way of grouping changes in the list (GET and POST /api/grouping). */
export interface RegroupedResponse {
  grouping: string;
  /** The groups that are not the same in every way, with their number in the whole list. */
  groups: Group[];
  /** The files of the groups that they take the place of. */
  replaced: string[];
  total_groups: number;
  total_files: number;
}

export type DecisionValue = "" | "delete" | "ignore";

// ---------------------------------------------------------------------------
// SSE event payloads (discriminated union keyed by event name)
// ---------------------------------------------------------------------------

export interface ScanLogEvent {
  event: "log";
  msg: string;
}

export interface ScanStageEvent {
  event: "stage";
  stage_name: string;
  completed: number;
  total: number;
  files_per_sec: number;
}

export interface ScanFinishedEvent {
  event: "finished";
  output_path: string;
}

export interface ScanFailedEvent {
  event: "failed";
  msg: string;
}

export interface ScanCompletedEmptyEvent {
  event: "completed_empty";
}

// The two calibration events carry NO `event` key: the backend sends the name
// in the SSE frame's `event:` line and `data:` is the bare payload dict
// (app/web/routes/scan.py — `_append_and_fanout("hash_pool_measured", rates)`),
// so the name reaches the client as the EventSource listener name, never as a
// payload field (#796).
export interface ScanHashPoolMeasuredEvent {
  // Informational payload — surface in the log; shape varies by pool type.
  [key: string]: unknown;
}

export interface ScanReadKneeMeasuredEvent {
  device: string;
  knee: number;
  // Additional fields may be present; forward-compatible.
  [key: string]: unknown;
}

/**
 * Union of all SSE payload shapes. The first five carry an `event` field the
 * client fills in (useScanSSE synthesises it for its own log/failed events);
 * the two calibration payloads above carry none — the event NAME always comes
 * from the SSE frame, so the listener name is the real discriminant (#796).
 */
export type ScanEvent =
  | ScanLogEvent
  | ScanStageEvent
  | ScanFinishedEvent
  | ScanFailedEvent
  | ScanCompletedEmptyEvent
  | ScanHashPoolMeasuredEvent
  | ScanReadKneeMeasuredEvent;

// ---------------------------------------------------------------------------
// POST /api/scan request body
// ---------------------------------------------------------------------------

export interface WebScanRequest {
  sources: Record<string, string>;
  output_path: string;
  recursive_map?: Record<string, boolean>;
  threshold?: number;
  mean_color_threshold?: number;
  dhash_threshold?: number;
  limit?: number;
  workers?: number;
  exif_workers?: number;
  hash_pool?: string;
  auto_select_enabled?: boolean;
  auto_select_aggressive_delete?: boolean;
  auto_select_confirm_below?: ConfirmBelow;
  /** PR-4a — the rule toggles; omitted, the server reads settings. */
  auto_select_rules?: Partial<RuleToggles>;
  /** GROUPING 20 — omitted, the server reads settings. */
  burst_grouping?: BurstGrouping;
  autotune_read_knee?: boolean;
  autotune_knees?: Record<string, number>;
  /** Also those that have not changed since an earlier scan read them. */
  read_every_file?: boolean;
  /** The language of the summary in the scan log. */
  locale?: string;
}

// ---------------------------------------------------------------------------
// GET /api/fs/browse response
// ---------------------------------------------------------------------------

export interface FsEntry {
  name: string;
  path: string;
  is_dir: boolean;
  is_manifest: boolean;
}

export interface FsBrowseResponse {
  path: string;
  parent: string | null;
  entries: FsEntry[];
}

// ---------------------------------------------------------------------------
// GET /api/settings response / PATCH /api/settings request
// ---------------------------------------------------------------------------

/** The server-allowlisted settings keys with their value types. */
export interface SettingsMap {
  "sorting.defaults": unknown;
  "ui.prune_singletons": unknown;
  "ui.scan_dialog.autotune_read_knee": unknown;
  "ui.locale"?: string | null;
  /** ScanDialog source persistence (#678-E / s23a/s23b): [{path, recursive}, ...]. */
  "sources.list"?: unknown;
  /** ScanDialog output-path persistence (#678-E / s23a/s23b). */
  "sources.output"?: string | null;
  /**
   * ActionDialog "Recent" list (#741 sub-item B): an array of
   * [field-or-null, pattern] tuples, most-recent-first, capped at 10. Same
   * settings.json key the Qt select_dialog.py uses — see
   * frontend/src/lib/recentPatterns.ts.
   */
  "ui.action_dialog.recent_patterns"?: unknown;
  /**
   * ScanDialog exif-worker count (#652): GET /api/settings serves this key
   * (see app/web/routes/settings.py `_WEB_SETTINGS_KEYS`), so the type must
   * declare it to stay in sync with the backend contract (#796).
   */
  "scan.exif_workers"?: number | null;
  /**
   * Cloud-analysis opt-in (privacy policy): GET /api/settings serves it.
   * Default false; setting only — no backend consumer reads it yet.
   */
  "scan.cloud_analysis_opt_in"?: boolean | null;
  /**
   * Auto-select confirm threshold (PRD v2 PR-3): GET /api/settings serves it
   * and ScanDialog persists it. "high" | "medium"; the server resolves any
   * other stored value to "high".
   */
  "scan.auto_select.confirm_below"?: ConfirmBelow | null;
  /**
   * PR-4a rule toggles: GET /api/settings serves the stored object and
   * ScanDialog persists all five ids. Unknown ids and non-boolean values are
   * refused with 422; the client resolves a missing id to its default.
   */
  "scan.auto_select.rules"?: Partial<Record<string, unknown>> | null;
  /** The keys panel of "Decide one by one" has opened by itself once. */
  "ui.decide_view.keys_seen"?: boolean | null;
  /** The places of the simple way, as the user left them. */
  "simple.places"?: { chosen: string[]; added: string[] } | null;
  /** GROUPING 20: how a new list opens; any other value is refused with 422. */
  "scan.burst_grouping"?: BurstGrouping | null;
}

// ---------------------------------------------------------------------------
// GET /api/i18n/{locale}
// ---------------------------------------------------------------------------

export interface I18nResponse {
  locale: string;
  strings: Record<string, string>;
  available: [string, string][];
}

// ---------------------------------------------------------------------------
// Phase 2C1 — file-mutating route request / response types.
// Mirrors app/web/models.py and app/web/routes/execute.py exactly.
// ---------------------------------------------------------------------------

// POST /api/execute/question

export type ExecuteQuestionRequest = Pick<ExecuteRequest, "manifest_path" | "scope_paths">;

// POST /api/execute

export interface ExecuteRequest {
  manifest_path: string;
  scope_paths?: string[] | null;
  /** The drives where the user agreed that files are gone for good. Elsewhere a file goes
   *  only into a recycle bin, or stays. */
  for_good?: string[];
  /** A8: locked rows the user confirmed by name. Never a boolean force. */
  confirmed_locked?: string[];
  /** lib/listState.ts of the list shown. Another list in the file: 409 list_changed. */
  shown_state?: number;
}

export interface ExecuteResult {
  success_paths: string[];
  /** Each element is a [path, reason] pair. */
  failed: [string, string][];
  ignored: string[];
  missing: string[];
  /** Of success_paths too: gone, but still marked in the list file. */
  db_write_failed: string[];
  /** Of success_paths too: gone, although the delete reported an error. */
  gone_with_error?: string[];
  /** The one of them that was to go to the Recycle Bin, and is gone for good. */
  past_bin?: string | null;
  /** An error ended the deletes early. */
  stopped?: boolean;
  log_path: string | null;
  /** null: the list could not be read again. */
  groups: Group[] | null;
}

// POST /api/remove

export interface RemoveRequest {
  manifest_path: string;
  file_paths: string[];
  confirmed_locked?: string[];
  /** They stay in the review without their delete mark: the clips of skipped photos. */
  unmark?: string[];
}

export interface RemoveResult {
  removed: number;
  /** null: the list could not be read again. */
  groups: Group[] | null;
}

// POST /api/restore (#909 — the Undo of an immediate Skip)

export interface RestoreRequest {
  manifest_path: string;
  file_paths: string[];
  confirmed_locked?: string[];
  /** Rows that were locked before the skip: they come back locked (#1007). */
  relock?: string[];
  /** Rows that come back without their delete mark: clips of photos that stay by now. One
   *  that is still in the review loses its mark, and is not in `file_paths`. */
  unmark?: string[];
  /** Clips that the skip had freed: they get their delete mark back. One that is still in
   *  the review is not in `file_paths`. */
  mark?: string[];
}

export interface RestoreResult {
  restored: number;
  groups: Group[] | null;
}

// POST /api/prune

export interface PruneRequest {
  manifest_path: string;
  include_actioned?: boolean;
  /**
   * Explicit-list prune (#686): when set, prune EXACTLY these paths (intersected
   * server-side with the actual singletons, under-roots, unlocked) instead of by
   * category. Mirrors the Qt desktop's `_apply_singleton_prune(to_prune)`. When
   * omitted, the server keeps the category behaviour (all plain + optionally all
   * actioned via `include_actioned`).
   */
  paths?: string[];
  /**
   * #983 / A8: the locked singletons the user confirmed by name. Without a name
   * the server refuses (409 `locked_paths`) any locked singleton in scope. A
   * named singleton is pruned and unlocked in the same write.
   */
  confirmed_locked?: string[];
}

export interface PruneResult {
  pruned: string[];
  locked_skipped: string[];
  groups: Group[] | null;
}

// POST /api/prune/candidates (#686)

export interface PruneCandidatesRequest {
  manifest_path: string;
}

export interface PruneCandidatesResult {
  plain: string[];
  actioned: string[];
  locked: string[];
}

// POST /api/save

export interface SaveRequest {
  manifest_path: string;
  target_path?: string | null;
}

export interface SaveResult {
  saved_to: string;
  updated: number;
}

// POST /api/reveal

export interface RevealRequest {
  file_path: string;
}

export interface RevealResult {
  status: string;
}

// ---------------------------------------------------------------------------
// 409 error body shapes from the execute routes.
// The server returns { detail: { code, locked_paths? } } on 409.
// ---------------------------------------------------------------------------

export interface LockedPathsError {
  code: "locked_paths";
  locked_paths: string[];
  // Present on the bulk-decide route (#674): the FULL matched count, so the
  // ActionDialog can size the unlocked subset (matched_total - locked_paths)
  // without a separate preview. Absent on the execute/remove 409s.
  matched_total?: number;
}

export interface ExecuteAlreadyRunningError {
  code: "execute_already_running";
}

// ---------------------------------------------------------------------------
// POST /api/action/bulk-decide request / response types.
// ---------------------------------------------------------------------------

export interface BulkDecideRequest {
  manifest_path: string;
  field: string;
  pattern: string;
  action: string;
  confirmed_locked?: string[];
  // #674 — apply the decision to the unlocked subset only (mutually exclusive
  // with confirmed_locked). Omitted/false on every other call.
  skip_locked?: boolean;
  preview?: boolean;
  /** `listState` of the list shown. Without it the answer is the whole list. */
  shown_state?: number;
  /** The way of grouping shown. Another one in the file: 409 list_changed. */
  grouping?: string;
}

export interface BulkDecideResult {
  matched: number;
  affected_paths: string[];
  /** Clips that lost their delete mark, because their photo is kept or skipped. */
  freed_clips?: string[];
  /** "decision" | "lock" | "unlock" — the action that was applied (or would be applied in preview mode). */
  action_applied: string;
  /** The whole list after the write; empty when `changed` is given. */
  groups: Group[];
  /** The files the write changed, when the rest of the list is as `shown_state` says. */
  changed?: RowState[] | null;
}

// ---------------------------------------------------------------------------
// POST /api/action/decide-group: one decision about a whole group
// ---------------------------------------------------------------------------

/** One file's mark and lock. */
export interface RowState {
  file_path: string;
  decision: DecisionValue;
  locked: boolean;
}

/** The complete wanted state: a file in neither list loses its delete mark. */
export interface DecideGroupRequest {
  manifest_path: string;
  /** The files shown in this group: the server writes nothing when they are others now. */
  file_paths: string[];
  delete_paths: string[];
  /** Files that end as kept and locked. */
  lock_paths: string[];
  confirmed_locked: string[];
}

export interface DecideGroupResult {
  before: RowState[];
  after: RowState[];
  handled_before: boolean;
  /** The files that were not handled before: what an Undo opens again. */
  opened_by_undo: string[];
}

/** Several groups in one step: all of them are saved, or none. */
export interface DecideGroupsRequest {
  manifest_path: string;
  groups: (Pick<DecideGroupRequest, "file_paths"> &
    Partial<Pick<DecideGroupRequest, "delete_paths" | "lock_paths">>)[];
  /** Every file stays as it is marked and locked in the list file. */
  as_marked?: boolean;
}

/** In the order of the request. */
export interface DecideGroupsResult {
  groups: DecideGroupResult[];
}
