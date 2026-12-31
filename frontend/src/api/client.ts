// Typed fetch wrappers for every endpoint in the 2B1 API contract.
// Base URL is same-origin in prod; set VITE_API_BASE for dev proxy override.

import { isVideoPath } from "@/lib/videoPath";
import type {
  BulkDecideRequest,
  BulkDecideResult,
  DecideGroupRequest,
  DecideGroupResult,
  DecideGroupsRequest,
  DecideGroupsResult,
  DecisionValue,
  ExecuteQuestionRequest,
  ExecuteRequest,
  ExecuteResult,
  FsBrowseResponse,
  I18nResponse,
  LockedPathsError,
  ManifestResponse,
  RegroupedResponse,
  PruneCandidatesRequest,
  PruneCandidatesResult,
  PruneRequest,
  PruneResult,
  RemoveRequest,
  RemoveResult,
  RestoreRequest,
  RestoreResult,
  RevealRequest,
  RevealResult,
  SaveRequest,
  SaveResult,
  SettingsMap,
  WebScanRequest,
} from "./types";
import type { ExecuteDrive } from "@/lib/simple/question";
import type { Clearing, Overview, Part, Places, Unreadable } from "@/lib/simple/types";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Throw an Error with status + server detail message on non-2xx responses. */
async function checkResponse(res: Response): Promise<void> {
  if (res.ok) return;
  let detail: string = res.statusText;
  try {
    const body = (await res.json()) as { detail?: unknown };
    const d = body.detail;
    if (typeof d === "string") {
      detail = d;
    } else if (
      d !== null &&
      typeof d === "object" &&
      typeof (d as { message?: unknown }).message === "string"
    ) {
      // Several backend errors return a {code, message} object (path
      // validation, reveal permission, invalid regex, transcode). Surface
      // the human-readable message, not a raw JSON blob (#795).
      detail = (d as { message: string }).message;
    } else if (d !== undefined) {
      detail = JSON.stringify(d);
    }
  } catch {
    // body was not JSON; keep statusText
  }
  throw new Error(`HTTP ${res.status}: ${detail}`);
}

/** POST JSON, return parsed JSON typed as T. */
async function postJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  await checkResponse(res);
  return res.json() as Promise<T>;
}

/** GET, return parsed JSON typed as T. */
async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}${path}`);
  await checkResponse(res);
  return res.json() as Promise<T>;
}

/** PATCH JSON, return parsed JSON typed as T. */
async function patchJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  await checkResponse(res);
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------------------
// POST /api/scan
// ---------------------------------------------------------------------------

export interface StartScanResult {
  task_id: string;
}

export async function startScan(req: WebScanRequest): Promise<StartScanResult> {
  return postJson<StartScanResult>("/api/scan", req);
}

// ---------------------------------------------------------------------------
// POST /api/scan/{id}/cancel
// ---------------------------------------------------------------------------

export interface CancelScanResult {
  status: "cancel_requested";
}

export async function cancelScan(taskId: string): Promise<CancelScanResult> {
  return postJson<CancelScanResult>(`/api/scan/${taskId}/cancel`, {});
}

// ---------------------------------------------------------------------------
// GET /api/scan/{id}/events  — SSE stream URL helper (not a fetch wrapper)
// ---------------------------------------------------------------------------

/** Returns the URL string to pass to `new EventSource(...)`. */
export function scanEventsUrl(taskId: string): string {
  return `${BASE}/api/scan/${taskId}/events`;
}

// ---------------------------------------------------------------------------
// GET /api/manifest?path=<path>
// ---------------------------------------------------------------------------

export async function getManifest(path: string): Promise<ManifestResponse> {
  return getJson<ManifestResponse>(
    `/api/manifest?path=${encodeURIComponent(path)}`
  );
}

/** The list in another way of grouping, without going over to it. */
export async function getGrouping(path: string, way: string): Promise<RegroupedResponse> {
  const query = `path=${encodeURIComponent(path)}&grouping=${encodeURIComponent(way)}`;
  return getJson<RegroupedResponse>(`/api/grouping?${query}`);
}

/** Read the list in this way of grouping from now on. */
export async function postGrouping(path: string, way: string): Promise<RegroupedResponse> {
  return postJson<RegroupedResponse>("/api/grouping", { manifest_path: path, grouping: way });
}

// ---------------------------------------------------------------------------
// PATCH /api/decision
// ---------------------------------------------------------------------------

export interface DecisionEntry {
  file_path: string;
  decision: DecisionValue;
  /**
   * A7: the row's lock, written in the same statement as its decision.
   * Omitted = today's rule. Only Undo sends it (`locked: before.locked`).
   */
  locked?: boolean;
}

export interface PatchDecisionsResult {
  updated: number;
}

export async function patchDecisions(
  manifestPath: string,
  decisions: DecisionEntry[],
  opts?: {
    confirmedLocked?: string[];
    /** Also set "handled" on these files, in the same write. */
    handled?: { file_paths: string[]; value: boolean };
  }
): Promise<PatchDecisionsResult> {
  // A6: the locked rows the user confirmed, by name. Never a boolean force.
  return patchJsonOrConflict<PatchDecisionsResult>("/api/decision", {
    manifest_path: manifestPath,
    decisions,
    confirmed_locked: opts?.confirmedLocked ?? [],
    ...(opts?.handled === undefined ? {} : { handled: opts.handled }),
  });
}

// ---------------------------------------------------------------------------
// PATCH /api/lock
// ---------------------------------------------------------------------------

export interface LockEntry {
  file_path: string;
  locked: boolean;
}

export interface PatchLocksResult {
  updated: number;
}

export async function patchLocks(
  manifestPath: string,
  locks: LockEntry[]
): Promise<PatchLocksResult> {
  return patchJson<PatchLocksResult>("/api/lock", {
    manifest_path: manifestPath,
    locks,
  });
}

// ---------------------------------------------------------------------------
// GET /api/settings
// ---------------------------------------------------------------------------

export async function getSettings(): Promise<SettingsMap> {
  return getJson<SettingsMap>("/api/settings");
}

// ---------------------------------------------------------------------------
// PATCH /api/settings
// ---------------------------------------------------------------------------

export interface PatchSettingsResult {
  updated: number;
}

export async function patchSettings(
  updates: Partial<SettingsMap>
): Promise<PatchSettingsResult> {
  return patchJson<PatchSettingsResult>("/api/settings", { updates });
}

// ---------------------------------------------------------------------------
// GET /api/fs/browse?path=<dir|empty>
// ---------------------------------------------------------------------------

export async function browseFs(path?: string): Promise<FsBrowseResponse> {
  const qs = path !== undefined ? `?path=${encodeURIComponent(path)}` : "";
  return getJson<FsBrowseResponse>(`/api/fs/browse${qs}`);
}

// ---------------------------------------------------------------------------
// Phase 2C1 — file-mutating routes
// ---------------------------------------------------------------------------

/**
 * Typed error thrown when the server returns HTTP 409 on the execute/remove
 * routes.  Two discriminated variants mirror the backend detail shapes:
 *   code "locked_paths"          — LockedPathsError
 *   code "execute_already_running" — plain {code}
 *
 * Callers check `err instanceof ApiConflictError` and inspect `err.code`.
 */
export class ApiConflictError extends Error {
  readonly code: string;
  readonly lockedPaths: string[] | null;
  // The FULL matched count carried by the bulk-decide 409 (#674); null on the
  // execute/remove 409s which don't send it. Lets the ActionDialog size the
  // unlocked subset without a stale preview.
  readonly matchedTotal: number | null;

  constructor(
    code: string,
    lockedPaths: string[] | null = null,
    matchedTotal: number | null = null,
  ) {
    super(`409 Conflict: ${code}`);
    this.name = "ApiConflictError";
    this.code = code;
    this.lockedPaths = lockedPaths;
    this.matchedTotal = matchedTotal;
  }
}

/**
 * Fetch JSON with special handling for 409 responses: parses the detail
 * body and throws ApiConflictError instead of a generic Error. Shared by
 * postJsonOrConflict (execute/remove) and patchJsonOrConflict (decision).
 */
async function jsonOrConflict<T>(
  method: "POST" | "PATCH",
  path: string,
  body: unknown
): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (res.status === 409) {
    let code = "conflict";
    let lockedPaths: string[] | null = null;
    let matchedTotal: number | null = null;
    try {
      const errBody = (await res.json()) as { detail?: unknown };
      const detail = errBody.detail as LockedPathsError | { code: string } | undefined;
      if (detail && typeof detail === "object" && "code" in detail) {
        code = detail.code;
        if (code === "locked_paths" && "locked_paths" in detail) {
          lockedPaths = (detail as LockedPathsError).locked_paths;
          // matched_total is sent by bulk-decide (#674) and decision (#733);
          // execute/remove omit it.
          const mt = (detail as LockedPathsError).matched_total;
          if (typeof mt === "number") {
            matchedTotal = mt;
          }
        }
      }
    } catch {
      // body not JSON; keep defaults
    }
    throw new ApiConflictError(code, lockedPaths, matchedTotal);
  }

  await checkResponse(res);
  return res.json() as Promise<T>;
}

async function postJsonOrConflict<T>(path: string, body: unknown): Promise<T> {
  return jsonOrConflict<T>("POST", path, body);
}

async function patchJsonOrConflict<T>(path: string, body: unknown): Promise<T> {
  return jsonOrConflict<T>("PATCH", path, body);
}

// POST /api/execute

export async function postExecute(req: ExecuteRequest): Promise<ExecuteResult> {
  return postJsonOrConflict<ExecuteResult>("/api/execute", req);
}

/** What becomes of the files on each drive when they are executed now. Changes nothing. */
export async function postExecuteQuestion(
  req: ExecuteQuestionRequest
): Promise<{ drives: Record<string, ExecuteDrive> }> {
  return postJson("/api/execute/question", req);
}

// POST /api/remove

export async function postRemove(req: RemoveRequest): Promise<RemoveResult> {
  return postJsonOrConflict<RemoveResult>("/api/remove", req);
}

// POST /api/restore (#909) — 409 locked_paths (#981) routes to LockConfirmDialog.

export async function postRestore(req: RestoreRequest): Promise<RestoreResult> {
  return postJsonOrConflict<RestoreResult>("/api/restore", req);
}

// POST /api/prune

export async function postPrune(req: PruneRequest): Promise<PruneResult> {
  return postJsonOrConflict<PruneResult>("/api/prune", req);
}

// POST /api/prune/candidates (#686)

export async function postPruneCandidates(
  req: PruneCandidatesRequest
): Promise<PruneCandidatesResult> {
  return postJson<PruneCandidatesResult>("/api/prune/candidates", req);
}

// POST /api/save

export async function postSave(req: SaveRequest): Promise<SaveResult> {
  return postJson<SaveResult>("/api/save", req);
}

// POST /api/reveal

export async function postReveal(req: RevealRequest): Promise<RevealResult> {
  return postJson<RevealResult>("/api/reveal", req);
}

// POST /api/action/bulk-decide

export async function bulkDecide(req: BulkDecideRequest): Promise<BulkDecideResult> {
  return postJsonOrConflict<BulkDecideResult>("/api/action/bulk-decide", req);
}

// POST /api/action/decide-group

export async function decideGroup(req: DecideGroupRequest): Promise<DecideGroupResult> {
  return postJsonOrConflict<DecideGroupResult>("/api/action/decide-group", req);
}

// POST /api/action/decide-groups

export async function decideGroups(req: DecideGroupsRequest): Promise<DecideGroupsResult> {
  return postJsonOrConflict<DecideGroupsResult>("/api/action/decide-groups", req);
}

// ---------------------------------------------------------------------------
// GET /api/i18n/{locale}
// ---------------------------------------------------------------------------

export { type I18nResponse } from "./types";

export async function getI18n(locale: string): Promise<I18nResponse> {
  return getJson<I18nResponse>("/api/i18n/" + locale);
}

// ---------------------------------------------------------------------------
// /api/cleaning — the simple way (app/web/routes/cleaning.py)
// ---------------------------------------------------------------------------

export async function getPlaces(): Promise<Places> {
  return getJson<Places>("/api/cleaning/places");
}

/** Without a path: the list that the simple way itself makes. */
export async function getCleaning(listPath?: string, part: Part = "first"): Promise<{ found: Overview | null }> {
  const query = listPath === undefined ? "" : `&list_path=${encodeURIComponent(listPath)}`;
  return getJson<{ found: Overview | null }>(`/api/cleaning?part=${part}${query}`);
}

/** The files that the scan of this list could not read, in the order of their paths. */
export async function getUnreadable(listPath: string): Promise<Unreadable[]> {
  const query = `list_path=${encodeURIComponent(listPath)}`;
  return (await getJson<{ files: Unreadable[] }>(`/api/cleaning/unreadable?${query}`)).files;
}

/** The bytes that still fit in the Recycle Bins of these drives. A drive without a bin is missing. */
export async function getBinRoom(drives: string[]): Promise<Record<string, number | null>> {
  const query = drives.map((drive) => `drives=${encodeURIComponent(drive)}`).join("&");
  return getJson<Record<string, number | null>>(`/api/cleaning/room?${query}`);
}

export async function keepCopy(listPath: string, path: string, keep: boolean): Promise<void> {
  await postJson("/api/cleaning/keep", { list_path: listPath, path, keep });
}

/** What the user agreed to: the copies, how many files that is with the clips of Live
 * Photos, and the drives without a bin. When the list is not like that, nothing goes. */
export async function startClearing(
  listPath: string,
  paths: string[],
  files: number,
  goneDrives: string[],
  awayDrives: string[]
): Promise<void> {
  await postJson("/api/cleaning/clear", {
    list_path: listPath,
    paths,
    files,
    for_good: goneDrives,
    away: awayDrives,
  });
}

export async function getClearing(): Promise<Clearing> {
  return getJson<Clearing>("/api/cleaning/progress");
}

export async function stopClearing(): Promise<void> {
  await postJson("/api/cleaning/stop", {});
}

export async function openRecycleBin(): Promise<void> {
  await postJson("/api/cleaning/open-bin", {});
}

// ---------------------------------------------------------------------------
// GET /api/image — URL helpers (not fetch wrappers; caller passes to <img src>)
// ---------------------------------------------------------------------------

/**
 * Returns the URL for a thumbnail image (size > 0).
 * Mirrors the thumbnail_url field already embedded in FileRow, but useful
 * when a component needs to construct the URL independently.
 */
export function thumbnailUrl(path: string, size: number = 128): string {
  return `${BASE}/api/image?path=${encodeURIComponent(path)}&size=${size}${isVideoPath(path) ? "&still=1" : ""}`;
}

/**
 * Returns the full-resolution image URL (size=0).
 * Callers must handle a 413 response (file_too_large_for_full_res) by
 * catching the load error on the <img> element.
 */
export function fullResUrl(path: string): string {
  return `${BASE}/api/image?path=${encodeURIComponent(path)}&size=0`;
}

/**
 * Returns the URL for the raw media stream (GET /api/media).
 * Used by <video src=...> for video rows. The server supports HTTP Range
 * so native browser video controls (seek, scrub) work correctly.
 *
 * When ``opts.transcode`` is "h264" the server lazily transcodes the
 * source to H.264 (cached) and serves the cached file.  Used by the
 * transcode-fallback swap-once logic in PreviewPane / FullResViewer.
 */
export function mediaUrl(path: string, opts?: { transcode?: "h264" }): string {
  const base = `${BASE}/api/media?path=${encodeURIComponent(path)}`;
  return opts?.transcode ? `${base}&transcode=${opts.transcode}` : base;
}
