// A review server in memory, for tests that compare the window with what was
// really saved. It answers the routes that read or write a list by the server's
// own rules (core/app_service), and every request waits until the test lets it
// go on: first it does its work, then its answer travels back.

import type {
  BulkDecideRequest,
  DecideGroupRequest,
  DecideGroupsRequest,
  DecisionValue,
  ExecuteRequest,
  FileRow,
  Group,
  PruneRequest,
  RemoveRequest,
  RestoreRequest,
  RowState,
} from "../api/types";
import { listState } from "../lib/listState";

export interface SavedRow {
  path: string;
  group: string;
  /** Its group in the stricter way of grouping, when that is another one. */
  part?: string;
  decision: DecisionValue;
  locked: boolean;
  suggestion: "keep" | "delete" | null;
  outcome: "" | "ignored" | "deleted";
  /** "/" when it is not given. */
  folder?: string;
  isVideo?: boolean;
  /** The Live Photo it is a still or the clip of. */
  capture?: string;
}

interface DecisionPatch {
  decisions: { file_path: string; decision: DecisionValue; locked?: boolean }[];
  confirmed_locked: string[];
  handled?: { file_paths: string[]; value: boolean };
}

/** Only a group that shows a still and a video of a capture says so (review_view.py). */
const liveCapture = ({ capture }: SavedRow, shown: readonly SavedRow[]): string | null => {
  const own = shown.filter((row) => capture !== undefined && row.capture === capture);
  const isLive = own.some((row) => row.isVideo) && own.some((row) => !row.isVideo);
  return isLive ? capture! : null;
};

/**
 * Worked out again for the files that are shown (best_copy_plan in auto_select.py). When
 * the best copy has gone, the next one is kept: the first that "Keep best" would delete.
 */
const suggestionOf = (row: SavedRow, shown: readonly SavedRow[]): SavedRow["suggestion"] => {
  const hasBest = shown.some((one) => one.suggestion === "keep");
  const next = hasBest ? undefined : shown.find((one) => one.suggestion === "delete");
  return row === next ? "keep" : row.suggestion;
};

/** What goes wrong with a request, if anything. */
export type Trouble = "refused" | "answer-lost" | null;

/** One request on its way. Each `step` takes it one stage further. */
export interface Travelling {
  route: string;
  list: string;
  /** Before the server has done its work; only then can there be trouble. */
  isGoing: boolean;
  step(trouble?: Trouble): void;
}

class Refusal extends Error {
  constructor(readonly detail: object) {
    super("refused");
  }
}

export class SavedList {
  /** The files whose group was answered: a group is handled when each of its files is. */
  private answered = new Set<string>();
  deleted: string[] = [];
  /** Execute deletes them from the disk, but cannot write it down: they stay in the list. */
  cannotWrite: readonly string[] = [];
  /** A file that cannot be deleted now: another program holds it open, say. */
  isHeldOpen: (path: string) => boolean = () => false;
  /** Not on the disk now: the file was deleted elsewhere, or its whole folder is away. */
  isGone: (path: string) => boolean = () => false;
  isAway: (folder: string) => boolean = () => false;

  constructor(
    public rows: SavedRow[],
    /** The way of grouping in use; a list that has none is from an older server. */
    public way?: string
  ) {}

  /** A photo of this clip in its folder was skipped, so it is still on the disk. */
  private isPhotoSkipped(clip: SavedRow): boolean {
    return this.photosOf(clip).some((row) => row.outcome === "ignored");
  }

  isThere = (row: SavedRow): boolean =>
    row.outcome !== "deleted" && !this.isGone(row.path) && !this.isAway(row.folder ?? "/");

  private photosOf({ isVideo, capture, group, folder }: SavedRow): SavedRow[] {
    if (!isVideo || capture === undefined) return [];
    return this.rows.filter(
      (row) =>
        !row.isVideo && row.capture === capture && row.group === group && row.folder === folder
    );
  }

  private groupOf = (row: SavedRow, way = this.way): string =>
    way === "look_alikes" ? (row.part ?? row.group) : row.group;

  isHandled = (group: string): boolean =>
    this.rows.every((row) => row.group !== group || this.answered.has(row.path));

  /** In another window. */
  setHandled(group: string): void {
    for (const row of this.rows) if (row.group === group) this.answered.add(row.path);
  }

  /** What the review shows: a file alone in its group only when it is marked, and then
   *  not among the groups of the list (_shown_groups in manifest_repository.py). */
  view(way = this.way): Group[] {
    const byGroup = new Map<string, SavedRow[]>();
    for (const row of this.rows) {
      if (row.outcome !== "") continue;
      const name = this.groupOf(row, way);
      byGroup.set(name, [...(byGroup.get(name) ?? []), row]);
    }
    const all = [...byGroup.values()];
    const listed = all.filter((rows) => rows.length > 1);
    const alone = all.filter(
      ([row, ...others]) =>
        others.length === 0 && row.part !== undefined && ["delete", "ignore"].includes(row.decision)
    );
    return [...listed, ...alone]
      .map((rows, i) => ({
        group_number: i < listed.length ? i + 1 : listed.length - i - 1,
        member_count: rows.length,
        handled: rows.every((row) => this.answered.has(row.path)),
        items: rows.map(
          (row) =>
            ({
              file_path: row.path,
              basename: row.path.slice(1),
              folder: row.folder ?? "/",
              media_type: row.isVideo ? "video" : "image",
              live_capture: liveCapture(row, rows),
              photo_skipped: this.isPhotoSkipped(row),
              user_decision: row.decision,
              is_locked: row.locked,
              suggestion:
                suggestionOf(row, rows) === "delete" && this.isPhotoSkipped(row)
                  ? null
                  : suggestionOf(row, rows),
              confidence_level: "medium",
              file_size_bytes: 1,
              action: "",
              similarity: { kind: "near_dup", percent: 95 },
              score: null,
              pixel_width: null,
              pixel_height: null,
              shot_date: null,
              creation_date: null,
              thumbnail_url: "",
            }) as FileRow
        ),
      }));
  }

  private totals(way = this.way) {
    const listed = this.view(way).filter((group) => group.group_number > 0);
    return {
      total_groups: listed.length,
      total_files: listed.reduce((count, group) => count + group.items.length, 0),
    };
  }

  /** What `way` changes: the groups that are not the same in both (review_service.py). */
  private regrouped(way: string): unknown {
    const names = new Set(
      this.rows.filter((row) => (row.part ?? row.group) !== row.group).map((row) => row.group)
    );
    const replaced = this.rows
      .filter((row) => row.outcome === "" && names.has(row.group))
      .map((row) => row.path);
    const groups = this.view(way).filter((group) =>
      group.items.some((row) => replaced.includes(row.file_path))
    );
    return { grouping: way, groups, replaced, ...this.totals(way) };
  }

  private named(paths: readonly string[]): SavedRow[] {
    return this.rows.filter((row) => paths.includes(row.path));
  }

  private refuseLocked(rows: readonly SavedRow[], confirmed: readonly string[]): void {
    const locked = rows.filter((row) => row.locked && !confirmed.includes(row.path));
    if (locked.length === 0) return;
    throw new Refusal({ code: "locked_paths", locked_paths: locked.map((row) => row.path) });
  }

  private move(
    paths: readonly string[],
    confirmed: readonly string[],
    from: SavedRow["outcome"],
    to: SavedRow["outcome"],
    relock: readonly string[] = [],
    unmark: readonly string[] = [],
    mark: readonly string[] = []
  ): string[] {
    const rows = this.named(paths).filter((row) => row.outcome === from);
    this.refuseLocked(rows, confirmed);
    for (const row of rows) {
      row.outcome = to;
      row.locked = relock.includes(row.path);
      if (row.decision === "delete" && unmark.includes(row.path)) row.decision = "";
      else if (row.decision === "" && mark.includes(row.path)) row.decision = "delete";
    }
    return rows.map((row) => row.path);
  }

  /** Clips that stay in the review while their photo leaves it, or comes back. */
  private inReview(paths: readonly string[], decision: DecisionValue): SavedRow[] {
    return this.named(paths).filter((row) => row.outcome === "" && row.decision === decision);
  }

  private remove({ file_paths, confirmed_locked = [], unmark = [] }: RemoveRequest): unknown {
    const freed = this.inReview(unmark, "delete");
    this.refuseLocked([...this.named(file_paths).filter((row) => row.outcome === ""), ...freed], confirmed_locked);
    for (const row of freed) [row.decision, row.locked] = ["", false];
    const removed = this.move(file_paths, confirmed_locked, "", "ignored");
    return { removed: removed.length, groups: this.view() };
  }

  private restore(body: RestoreRequest): unknown {
    const { file_paths, confirmed_locked = [], relock = [], unmark, mark = [] } = body;
    const marked = this.inReview(mark, "");
    const freed = this.inReview(unmark ?? [], "delete");
    this.refuseLocked([...marked, ...freed], confirmed_locked);
    this.refuseLocked(
      this.named(file_paths).filter((row) => row.outcome === "ignored"),
      confirmed_locked
    );
    for (const row of freed) [row.decision, row.locked] = ["", false];
    for (const row of marked) [row.decision, row.locked] = ["delete", relock.includes(row.path)];
    const back = this.move(file_paths, confirmed_locked, "ignored", "", relock, unmark, mark);
    return { restored: back.length + marked.length, groups: this.view() };
  }

  private singletons(): SavedRow[] {
    const shown = new Set(this.view().flatMap((g) => g.items.map((row) => row.file_path)));
    return this.rows.filter((row) => row.outcome === "" && !shown.has(row.path));
  }

  answer(route: string, body: unknown): unknown {
    switch (route) {
      case "/api/manifest":
        return { groups: this.view(), grouping: this.way, ...this.totals() };
      case "/api/grouping": {
        const { manifest_path: isChange, grouping } = body as Record<string, string>;
        if (isChange !== undefined) this.way = grouping;
        return this.regrouped(grouping);
      }
      case "/api/lock": {
        const { locks } = body as { locks: { file_path: string; locked: boolean }[] };
        for (const lock of locks) {
          for (const row of this.named([lock.file_path])) row.locked = lock.locked;
        }
        return { updated: locks.length };
      }
      case "/api/decision":
        return this.patchDecisions(body as DecisionPatch);
      case "/api/action/decide-group":
        return this.decideGroup(body as DecideGroupRequest);
      case "/api/action/decide-groups":
        if ((body as DecideGroupsRequest).as_marked) throw new Error("as_marked is not in this fake");
        return {
          groups: (body as DecideGroupsRequest).groups.map((group) =>
            this.decideGroup({ delete_paths: [], lock_paths: [], ...group, manifest_path: "", confirmed_locked: [] })
          ),
        };
      case "/api/action/bulk-decide":
        return this.bulkDecide(body as BulkDecideRequest);
      case "/api/remove":
        return this.remove(body as RemoveRequest);
      case "/api/restore":
        return this.restore(body as RestoreRequest);
      case "/api/prune/candidates": {
        const pathsWhere = (test: (row: SavedRow) => boolean) =>
          this.singletons().filter(test).map((row) => row.path);
        return {
          plain: pathsWhere((row) => !row.locked && row.decision === ""),
          actioned: pathsWhere((row) => !row.locked && row.decision !== ""),
          locked: pathsWhere((row) => row.locked),
        };
      }
      case "/api/prune": {
        const { paths = [], confirmed_locked = [] } = body as PruneRequest;
        const alone = this.singletons().map((row) => row.path);
        const pruned = this.move(
          paths.filter((path) => alone.includes(path)),
          confirmed_locked,
          "",
          "ignored"
        );
        return { pruned, locked_skipped: [], groups: this.view() };
      }
      case "/api/execute/question":
        // As a computer with one drive says it, whose Recycle Bin has room for all.
        return { drives: {} };
      case "/api/execute":
        return this.execute(body as ExecuteRequest);
      default:
        throw new Error(`no such route here: ${route}`);
    }
  }

  private patchDecisions(body: DecisionPatch): unknown {
    this.refuseLocked(
      this.named(body.decisions.map((d) => d.file_path)),
      body.confirmed_locked
    );
    for (const d of body.decisions) {
      for (const row of this.named([d.file_path])) {
        row.decision = d.decision;
        row.locked = d.locked ?? (row.locked && !body.confirmed_locked.includes(row.path));
      }
    }
    for (const row of this.named(body.handled?.file_paths ?? [])) {
      if (body.handled?.value) this.answered.add(row.path);
      else this.answered.delete(row.path);
    }
    return { updated: body.decisions.length };
  }

  private decideGroup(body: DecideGroupRequest): unknown {
    const group = this.view().find((g) =>
      g.items.some((row) => row.file_path === body.file_paths[0])
    );
    const paths = group?.items.map((row) => row.file_path) ?? [];
    if (paths.length !== body.file_paths.length || !paths.every((p) => body.file_paths.includes(p))) {
      throw new Refusal({ code: "group_changed" });
    }
    const rows = this.named(paths);
    const state = (row: SavedRow): RowState => ({
      file_path: row.path,
      decision: row.decision,
      locked: row.locked,
    });
    const wanted = (row: SavedRow): DecisionValue =>
      body.lock_paths.includes(row.path)
        ? ""
        : body.delete_paths.includes(row.path)
          ? "delete"
          : row.decision === "delete"
            ? ""
            : row.decision;
    this.refuseLocked(
      rows.filter((row) => wanted(row) !== row.decision),
      body.confirmed_locked
    );
    const before = rows.map(state);
    const handled_before = rows.every((row) => this.answered.has(row.path));
    for (const row of rows) {
      const decision = wanted(row);
      row.locked = body.lock_paths.includes(row.path) || (row.locked && decision === row.decision);
      row.decision = decision;
    }
    // Also the files that have left the review: one can come back.
    const all = this.rows.filter((row) => this.groupOf(row) === this.groupOf(rows[0]));
    const opened_by_undo = all.map(({ path }) => path).filter((path) => !this.answered.has(path));
    for (const { path } of all) this.answered.add(path);
    return { before, after: rows.map(state), handled_before, opened_by_undo };
  }

  /** The marked clips whose photos `kept` stay now (core/app_service/live_clips.py). */
  private freedBy(kept: readonly SavedRow[]): SavedRow[] {
    const isMarked = (row: SavedRow) => row.decision === "delete" && !kept.includes(row);
    const inList = this.rows.filter((row) => row.outcome === "" && row.capture !== undefined);
    return inList.filter((clip) => {
      if (!isMarked(clip)) return false;
      const own = this.photosOf(clip).filter((row) => row.outcome === "");
      if (own.some((photo) => kept.includes(photo))) return true;
      // The last clip of a copy in another folder, when it went with its own photos.
      const capture = inList.filter((row) => row.capture === clip.capture && row.group === clip.group);
      const videos = capture.filter((row) => row.isVideo);
      const isLeftOver = (row: SavedRow) =>
        this.photosOf(row).filter((photo) => photo.outcome === "").every(isMarked);
      const order = (row: SavedRow) => `${row.locked ? 1 : 0}${row.path}`;
      const first = videos.filter(isLeftOver).sort((a, b) => (order(a) < order(b) ? -1 : 1))[0];
      const isOwnFreed = videos.some((row) =>
        this.photosOf(row).some((photo) => kept.includes(photo))
      );
      const isCopyKept = capture.some((row) => !row.isVideo && kept.includes(row));
      return isCopyKept && !isOwnFreed && videos.every(isMarked) && first === clip;
    });
  }

  /** The clips that Set Action does not mark for delete although it found them: it found a
   *  photo of them too. */
  private leftWithPhotos(found: readonly SavedRow[], skipLocked: boolean): SavedRow[] {
    const isLeft = (row: SavedRow) => skipLocked && row.locked;
    const goes = (row: SavedRow) => row.decision === "delete" || (found.includes(row) && !isLeft(row));
    const clips = found.filter((row) => this.photosOf(row).some((photo) => found.includes(photo)));
    const left = clips.filter((clip) => {
      const photos = this.photosOf(clip).filter((photo) => photo.outcome !== "deleted");
      const isWithLocked = photos.some((photo) => found.includes(photo) && isLeft(photo));
      const isStaying = (photo: SavedRow) => photo.outcome === "ignored" || !goes(photo);
      return isWithLocked || photos.some(isStaying);
    });
    const others = clips.filter((clip) => !left.includes(clip));
    const lastOf = new Map<string, SavedRow>();
    const order = (row: SavedRow) => `${row.decision === "delete" ? 1 : 0}${row.path}`;
    for (const clip of [...others].sort((a, b) => (order(a) < order(b) ? -1 : 1))) {
      const capture = this.rows.filter(
        (row) => row.outcome === "" && row.capture === clip.capture && row.group === clip.group
      );
      const stays = (row: SavedRow) => !goes(row) || (row.decision !== "delete" && left.includes(row));
      const isNeeded = capture.some((row) => !row.isVideo && stays(row));
      const hasOther = capture.some((row) => row.isVideo && stays(row));
      const key = `${clip.group} ${clip.capture}`;
      if (isNeeded && !hasOther && !lastOf.has(key)) lastOf.set(key, clip);
    }
    return [...left, ...lastOf.values()];
  }

  private bulkDecide(body: BulkDecideRequest): unknown {
    const before = this.view();
    const { confirmed_locked = [] } = body;
    const inView = before.flatMap((g) => g.items.map((row) => row.file_path));
    let rows = this.named(inView.filter((path) => new RegExp(body.pattern).test(path)));
    let freed: SavedRow[] = [];
    const locks = body.action === "__lock__";
    const isLockVerb = locks || body.action === "__unlock__";
    if (isLockVerb) {
      for (const row of rows) row.locked = locks;
    } else {
      const staying =
        body.action === "delete" ? this.leftWithPhotos(rows, body.skip_locked === true) : [];
      rows = rows.filter((row) => !staying.includes(row));
      if (body.skip_locked === true) rows = rows.filter((row) => !row.locked);
      const isLeft = (row: SavedRow) => body.skip_locked === true && row.locked;
      freed = body.action === "delete" ? [] : this.freedBy(rows).filter((row) => !isLeft(row));
      this.refuseLocked([...rows, ...freed], confirmed_locked);
      for (const row of rows) {
        row.decision = body.action === "__ignore__" ? "ignore" : (body.action as DecisionValue);
      }
      for (const row of freed) row.decision = "";
      for (const row of [...rows, ...freed]) {
        row.locked = row.locked && !confirmed_locked.includes(row.path);
      }
    }
    const fits = body.shown_state === listState(before);
    return {
      matched: rows.length,
      affected_paths: rows.map((row) => row.path),
      freed_clips: freed.map((row) => row.path),
      action_applied: isLockVerb ? (locks ? "lock" : "unlock") : "decision",
      groups: fits ? [] : this.view(),
      changed: fits
        ? [...rows, ...freed].map(({ path, decision, locked }) => ({ file_path: path, decision, locked }))
        : null,
    };
  }

  /**
   * What an Execute of `planned` leaves, and why: a file held open, and the clip of a
   * photo that stays (ClipsOfExecute in core/app_service/live_clips.py).
   */
  private leftByDelete(planned: readonly SavedRow[]): Map<SavedRow, string> {
    const left = new Map(
      planned.filter((row) => this.isHeldOpen(row.path)).map((row) => [row, "file is in use"])
    );
    const isDeletedNow = (row: SavedRow) => planned.includes(row) && !left.has(row) && this.isThere(row);
    const leave = (clip: SavedRow) => left.set(clip, "clip_photo_not_deleted");
    const clips = planned.filter((row) => {
      const photos = this.photosOf(row);
      const isWith = photos.some((photo) => planned.includes(photo) || photo.outcome === "deleted");
      return isWith && photos.every((photo) => planned.includes(photo) || photo.outcome === "deleted");
    });
    planned
      .filter((row) => this.photosOf(row).some((photo) => planned.includes(photo) && left.has(photo)))
      .forEach(leave);
    for (const clip of clips) {
      const files = this.rows.filter(
        (row) => row.capture === clip.capture && row.group === clip.group && row.outcome !== "deleted"
      );
      const isSureGone = (row: SavedRow) => this.isGone(row.path) && !this.isAway(row.folder ?? "/");
      const isPhotoLeft = files.some((row) => !row.isVideo && !isDeletedNow(row) && !isSureGone(row));
      const hasClip = files.some((row) => row.isVideo && !isDeletedNow(row) && this.isThere(row));
      if (isPhotoLeft && !hasClip) leave(clip);
    }
    return left;
  }

  private execute(body: ExecuteRequest): unknown {
    const scope = body.scope_paths ?? null;
    const planned = this.view()
      .flatMap((g) => g.items)
      .filter((row) => row.user_decision !== "")
      .filter((row) => scope === null || scope.includes(row.file_path));
    const rows = this.named(planned.map((row) => row.file_path));
    this.refuseLocked(rows, body.confirmed_locked ?? []);
    if (body.shown_state !== undefined && body.shown_state !== listState(this.view())) {
      throw new Refusal({ code: "list_changed" });
    }
    const failed = this.leftByDelete(rows.filter((row) => row.decision === "delete"));
    const missing = rows.filter((row) => row.decision === "delete" && !this.isThere(row));
    for (const row of missing) failed.delete(row);
    const unwritten: string[] = [];
    for (const row of rows) {
      if (failed.has(row) || missing.includes(row)) continue;
      if (row.decision === "delete" && unwritten.length > 0) continue; // it has stopped
      if (row.decision === "delete") this.deleted.push(row.path);
      if (row.decision === "delete" && this.cannotWrite.includes(row.path)) {
        unwritten.push(row.path);
        continue;
      }
      row.outcome = row.decision === "delete" ? "deleted" : "ignored";
      row.locked = false;
    }
    const pathsOf = (outcome: SavedRow["outcome"]) =>
      rows.filter((row) => row.outcome === outcome).map((row) => row.path);
    return {
      success_paths: [...pathsOf("deleted"), ...unwritten],
      failed: [...failed].map(([row, reason]) => [row.path, reason]),
      ignored: pathsOf("ignored"),
      missing: missing.map((row) => row.path),
      db_write_failed: unwritten,
      stopped: unwritten.length > 0,
      log_path: null,
      groups: this.view(),
    };
  }
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

export class FakeReviewServer {
  /** Requests that wait for `step`, oldest first. */
  travelling: Travelling[] = [];
  settings: Record<string, unknown> = { "ui.prune_singletons": "never" };
  /** Called as the window sends a request; `SavedList.answer` gets the same object. */
  onSent: (body: object) => void = () => undefined;
  /** Called when a request has done its work and its answer gets lost. */
  onLost: (list: string) => void = () => undefined;

  constructor(readonly lists: ReadonlyMap<string, SavedList>) {}

  readonly fetch: typeof globalThis.fetch = async (input, init) => {
    const url = new URL(String(input), "http://localhost");
    if (url.pathname === "/api/settings") return json(this.settings);
    const query = Object.fromEntries(url.searchParams);
    const body = init?.body == null ? query : JSON.parse(String(init.body));
    const name: string = query.path ?? body.manifest_path;
    const list = this.lists.get(name)!;
    this.onSent(body);
    const trouble = await this.stage(url.pathname, name, true);
    if (trouble === "refused") return json({ detail: "database is locked" }, 500);
    let answer: Response;
    try {
      const said = list.answer(url.pathname, body) as object;
      answer = json(url.pathname === "/api/manifest" ? { manifest_path: name, ...said } : said);
    } catch (err) {
      if (!(err instanceof Refusal)) throw err;
      answer = json({ detail: err.detail }, 409);
    }
    if (trouble === "answer-lost") {
      this.onLost(name);
      throw new TypeError("Failed to fetch");
    }
    await this.stage(url.pathname, name, false);
    return answer;
  };

  private stage(route: string, list: string, isGoing: boolean): Promise<Trouble> {
    return new Promise((resolve) => {
      const request: Travelling = {
        route,
        list,
        isGoing,
        step: (trouble = null) => {
          this.travelling = this.travelling.filter((other) => other !== request);
          resolve(trouble);
        },
      };
      this.travelling = [...this.travelling, request];
    });
  }
}
