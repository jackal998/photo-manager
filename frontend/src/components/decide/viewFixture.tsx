// For the tests of "Decide one by one": the real view and the real stores, a small
// server in memory, pictures that load when the test says so, and a clock that
// stands still. A test presses keys and then reads what was saved.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";

import type {
  DecideGroupRequest,
  DecideGroupsRequest,
  FileRow,
  Group,
  RowState,
} from "@/api/types";
import { LockConfirmDialog } from "@/components/dialogs/LockConfirmDialog";
import { CLOSED } from "@/lib/decide/session";
import { useDecideKeysPanel } from "@/store/decideKeysPanel";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import { DECIDE_VIEW, decideBandTestid } from "@/testids";
import { DecideView } from "./DecideView";

export const LIST = "/data/scan.db";
export const OTHER_LIST = "/data/other.db";

/** `keep best` keeps the first file and marks the others, unless told otherwise. */
export function row(path: string, over: Partial<FileRow> = {}): FileRow {
  return {
    file_path: `/p/${path}`,
    basename: path,
    folder: "/p",
    action: "",
    user_decision: "",
    is_locked: false,
    is_ref_winner: false,
    similarity: { kind: "percent", percent: 95 },
    score: null,
    file_size_bytes: 1000,
    pixel_width: 400,
    pixel_height: 300,
    shot_date: "2026-03-01T10:15:02",
    thumbnail_url: `/thumb/${path}`,
    media_type: "image",
    confidence_level: "medium",
    suggestion: "delete",
    live_capture: null,
    ...over,
  } as FileRow;
}

export function group(n: number, rows: number | FileRow[] = 2, handled = false): Group {
  const items =
    typeof rows === "number"
      ? Array.from({ length: rows }, (_, i) =>
          row(`${n}-${i + 1}.jpg`, i === 0 ? { suggestion: "keep", is_ref_winner: true } : {})
        )
      : rows;
  return { group_number: n, member_count: items.length, items, handled };
}

/** A Live Photo: the picture and its clip. */
export const live = (name: string, suggestion: "keep" | "delete"): FileRow[] => [
  row(`${name}.heic`, { live_capture: name, suggestion }),
  row(`${name}.mov`, { live_capture: name, suggestion, media_type: "video" }),
];

// ---------------------------------------------------------------------------
// The server
// ---------------------------------------------------------------------------

interface Patch {
  decisions: { file_path: string; decision: RowState["decision"]; locked?: boolean }[];
  confirmed_locked: string[];
  handled?: { file_paths: string[]; value: boolean };
}

let saved: Group[] = [];
export const server = {
  decided: [] as DecideGroupRequest[],
  /** Pages of "Decide many at once". */
  pages: [] as DecideGroupsRequest[],
  /** Set: answers wait here until the test lets them through. */
  gates: null as (() => void)[] | null,
  refuseNext: null as Response | null,
  /** The next answer gets lost after the work was done. */
  loseNext: false,
  /** The list cannot be read. */
  isUnreadable: false,
  /** What the server has under OTHER_LIST; opening that list makes it `saved`. */
  other: [] as Group[],
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
export const broken = () => json({ detail: "disk full" }, 500);
export const lockedElsewhere = (...names: string[]) =>
  json({ detail: { code: "locked_paths", locked_paths: names.map((n) => `/p/${n}`) } }, 409);

export const savedRow = (name: string) =>
  saved.flatMap((g) => g.items).find((item) => item.basename === name)!;
export const savedGroup = (n: number) => saved.find((g) => g.group_number === n)!;
/** "k" kept, "d" marked, one letter per file; "?" as long as nobody decided. */
export const savedMarks = (n: number) =>
  savedGroup(n).handled
    ? savedGroup(n)
        .items.map((item) => (item.user_decision === "delete" ? "d" : "k"))
        .join("")
    : "?";

/** Another window has changed the list; this one learns it when it reads again. */
export function changeServer(groups: Group[]): void {
  saved = structuredClone(groups);
}
/** Groups leave the list of the server, and the others get new numbers. */
export function leaveServer(...gone: number[]): void {
  saved = saved
    .filter((g) => !gone.includes(g.group_number))
    .map((g, at) => ({ ...g, group_number: at + 1 }));
}
export async function readAgain(list = LIST): Promise<void> {
  await act(async () => {
    void useAppStore.getState().loadManifest(list);
    await vi.advanceTimersByTimeAsync(0);
  });
}

function readList(route: string): Response {
  const isOther = route.includes(encodeURIComponent(OTHER_LIST));
  if (isOther) saved = structuredClone(server.other);
  return json({ manifest_path: isOther ? OTHER_LIST : LIST, groups: saved });
}

function decideGroups(body: DecideGroupsRequest): Response {
  // Gone through once: it answers inside the click, so a long list must not be slow here.
  const byFirstFile = new Map(saved.map((g) => [g.items[0].file_path, g]));
  const targets = body.groups.map(({ file_paths }) => byFirstFile.get(file_paths[0]));
  const isOpen = (g: Group | undefined): g is Group => g !== undefined && !g.handled;
  const isAllMarked = (g: Group) => g.items.every((row) => row.user_decision === "delete");
  // All of them or none.
  if (!targets.every(isOpen) || (body.as_marked && targets.some(isAllMarked))) {
    return json({ detail: { code: "group_changed" } }, 409);
  }
  const groups = body.groups.map((one, at) =>
    decided(
      { manifest_path: body.manifest_path, confirmed_locked: [], delete_paths: [], lock_paths: [], ...one },
      targets[at],
      body.as_marked
    )
  );
  server.pages.push(body);
  return json({ groups });
}

function decide(body: DecideGroupRequest): Response {
  const target = saved.find((g) => g.items[0].file_path === body.file_paths[0])!;
  const result = decided(body, target);
  server.decided.push(body);
  return json(result);
}

function decided(body: DecideGroupRequest, target: Group, isAsMarked = false) {
  const state = (item: FileRow) =>
    ({ file_path: item.file_path, decision: item.user_decision, locked: item.is_locked }) as RowState;
  const before = target.items.map(state);
  const handled_before = target.handled ?? false;
  for (const item of isAsMarked ? [] : target.items) {
    if (body.lock_paths.includes(item.file_path)) {
      Object.assign(item, { user_decision: "", is_locked: true });
      continue;
    }
    const decision = body.delete_paths.includes(item.file_path)
      ? "delete"
      : item.user_decision === "delete"
        ? ""
        : item.user_decision;
    if (decision !== item.user_decision) {
      if (item.is_locked && !body.confirmed_locked.includes(item.file_path)) {
        throw new Error(`a locked file was changed without the question: ${item.file_path}`);
      }
      Object.assign(item, { user_decision: decision, is_locked: false });
    }
  }
  target.handled = true;
  const opened_by_undo = handled_before ? [] : target.items.map((row) => row.file_path);
  return { before, after: target.items.map(state), handled_before, opened_by_undo };
}

function patch(body: Patch): Response {
  for (const { file_path, decision, locked } of body.decisions) {
    const item = saved.flatMap((g) => g.items).find((r) => r.file_path === file_path);
    // One that has left the review is only in the file.
    if (item === undefined) continue;
    Object.assign(item, { user_decision: decision, is_locked: locked ?? item.is_locked });
  }
  const { handled } = body;
  if (handled) {
    const named = new Set(handled.file_paths);
    const isNamed = (item: FileRow) => named.has(item.file_path);
    for (const g of saved) if (g.items.some(isNamed)) g.handled = handled.value;
  }
  return json({ updated: body.decisions.length });
}

async function answer(...[input, init]: Parameters<typeof fetch>): Promise<Response> {
  const route = String(input);
  const refused = server.refuseNext;
  server.refuseNext = null;
  const isLost = server.loseNext;
  server.loseNext = false;
  if (server.gates) await new Promise<void>((go) => server.gates!.push(go));
  if (refused) return refused;
  const body = init?.body ? JSON.parse(String(init.body)) : null;
  if (isLost) {
    if (route.endsWith("/api/action/decide-group")) decide(body);
    if (route.endsWith("/api/action/decide-groups")) decideGroups(body);
    throw new TypeError("Failed to fetch");
  }
  if (server.isUnreadable && route.includes("/api/manifest")) throw new TypeError("Failed to fetch");
  if (route.endsWith("/api/action/decide-group")) return decide(body);
  if (route.endsWith("/api/action/decide-groups")) return decideGroups(body);
  if (route.endsWith("/api/decision")) return patch(body);
  if (route.includes("/api/manifest")) return readList(route);
  // Without a catalogue the texts of the code are shown.
  return json({ locale: "en", strings: {}, available: [] });
}

// ---------------------------------------------------------------------------
// Pictures
// ---------------------------------------------------------------------------

export const pictures = {
  /** Urls whose picture stays unread. */
  slow: (() => false) as (url: string) => boolean,
  /** Urls the browser cannot read. */
  broken: (() => false) as (url: string) => boolean,
  size: { width: 400, height: 300 },
  asked: [] as string[],
};

class FakeImage {
  naturalWidth = pictures.size.width;
  naturalHeight = pictures.size.height;
  private url = "";
  set src(url: string) {
    this.url = url;
    if (url) pictures.asked.push(url);
  }
  get src() {
    return this.url;
  }
  decode(): Promise<void> {
    if (pictures.slow(this.url)) return new Promise(() => undefined);
    return pictures.broken(this.url) ? Promise.reject(new Error("no picture")) : Promise.resolve();
  }
}

// ---------------------------------------------------------------------------
// The hand of the user
// ---------------------------------------------------------------------------

/** Let `ms` pass, and everything that is ready happen. */
export const wait = (ms = 0) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
/** The pictures are on the screen and the user has looked at them. */
export const look = async () => {
  await wait(20);
  await wait(400);
};
export function press(key: string, init: Partial<KeyboardEvent> = {}): void {
  const code = /^[0-9]$/.test(key) ? `Digit${key}` : "";
  fireEvent.keyDown(document.activeElement ?? document.body, { key, code, ...init });
}
export const letThrough = async () => {
  await act(async () => {
    server.gates?.splice(0).forEach((go) => go());
    await vi.advanceTimersByTimeAsync(0);
  });
};

export const openGroup = () => screen.queryByTestId(DECIDE_VIEW)?.getAttribute("data-group");
/** What the bands show, in the letters of `savedMarks`. */
export const shownMarks = (count: number) =>
  Array.from({ length: count }, (_, i) =>
    screen.getByTestId(decideBandTestid(i + 1)).getAttribute("data-mark") === "delete" ? "d" : "k"
  ).join("");

// ---------------------------------------------------------------------------
// The page
// ---------------------------------------------------------------------------

export function setUp(): void {
  vi.useFakeTimers({
    toFake: ["performance", "requestAnimationFrame", "cancelAnimationFrame", "setTimeout", "clearTimeout"],
  });
  vi.stubGlobal("Image", FakeImage);
  vi.stubGlobal("fetch", vi.fn(answer));
  Object.assign(server, { decided: [], pages: [], gates: null, refuseNext: null, other: [] });
  Object.assign(server, { loseNext: false, isUnreadable: false });
  Object.assign(pictures, {
    slow: () => false,
    broken: () => false,
    size: { width: 400, height: 300 },
    asked: [],
  });
  useDecideView.setState({ session: CLOSED, returnTo: null });
  useDecideKeysPanel.setState({ state: "closed" });
}

export async function tearDown(): Promise<void> {
  // The queue of writes outlives a test: an answer held back here, like the list
  // read again after a failed save, would hold up every write of the next one.
  const held = server.gates;
  server.gates = null;
  held?.forEach((go) => go());
  await wait(); // Pictures of the last key press may still be coming.
  vi.useRealTimers();
  vi.unstubAllGlobals();
}

export function loadList(groups: Group[]): void {
  saved = structuredClone(groups);
  act(() =>
    useAppStore.setState((s) => {
      s.manifest = {
        ...s.manifest,
        path: LIST,
        groups: structuredClone(groups),
        loading: false,
        error: null,
        confirmBelow: "high",
      };
      s.execute.lockConflict = null;
      s.toast = null;
      s.groupDecision = null;
    })
  );
}

/** The view at this group (or the first one left), looked at. */
export async function show(groups: Group[], at: number | null = null): Promise<void> {
  loadList(groups);
  render(
    <>
      <DecideView />
      <LockConfirmDialog />
    </>
  );
  act(() => useDecideView.getState().open(at));
  await look();
}
