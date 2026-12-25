// Watches a user of the store and the list files, and knows nothing about how the
// store works. These must hold whatever is refused, fails or comes late:
//
//   - A file gets a delete mark only from a press that showed it as marked for
//     delete, each press writes at most once, and never after a newer one.
//   - An Undo brings a delete mark back only on a file that its own action had
//     changed, and only while the file holds what that action made of it.
//   - An Undo opens a lock only when its own action has set it, or the user agreed to.
//   - An Undo names no file that the user has pressed something on after its action,
//     up to the moment it is sent: a mark, a lock, a Skip, or a decision for the group,
//     also when it changed nothing or failed. After Set Action, and after a decision
//     for the group that builds on what the Undo showed, it is only sure that no
//     delete mark comes back.
//   - A mark that the user set last and that is not in the file has been told. So
//     has a decision about a group, or an Undo, when it was the last press.
//   - A delete mark that a read of the list brings to the screen, after a read that
//     failed or after its own answer got lost and another list was opened, has a message
//     about it next to it, or the Undo of what made it, until the user presses again.
//   - A decision for a group never leaves every file of it marked for delete, on the
//     screen or in the file, unless all of them were shown so before: only marks on
//     chosen files, or by a pattern, can do that. And Keep best never marks the file that
//     is the best one of those the group has then.
//   - The clips of Live Photos go where their photos go: see clipWitness.ts, and for the
//     moment of Execute executeWitness.ts.

import type { DecisionValue, ExecuteRequest } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { BroughtMarks, deletesShown, type Kind } from "./broughtMarks";
import { ClipWitness, marksShown, type MarksShown, type TakenBack } from "./clipWitness";
import { ExecuteWitness, type SavedPress } from "./executeWitness";
import type { FakeReviewServer, SavedList } from "./fakeReviewServer";

interface Seen {
  kind: Kind;
  list: string;
  /** Of a mark: its files and value. The clips that go along with a photo are not named. */
  about: string;
  /** Of a mark: the files the user chose. Of a decision for a group: the files that the
   *  window showed as marked before, as "Done as marked" saves those as they are. */
  named: readonly string[];
  /** Of a mark: the files among them that are left for their lock. */
  left: readonly string[];
  shownBefore: MarksShown;
  isExecuting: boolean;
  /** What the window showed as marked for delete right after the press. */
  deletes: ReadonlySet<string>;
  /** Of an Undo: the message it belongs to; the press it takes back is one of these. */
  offer?: number;
  takesBack?: readonly number[];
  /** Locks that the user agreed to open. */
  agreed: readonly string[];
  /** "Done as marked", or the answer to its question about locks: it takes no suggestion. */
  isAsMarked?: boolean;
  /** Of a decision for a group: `named`, and what the window showed as marked when "Done as
   *  marked" was pressed that this is the answer for. */
  shownThen?: readonly string[];
  /** Its promise is done: whatever it had to send has been sent. */
  isOver?: boolean;
}

/** The user has pressed something on these files. */
interface Touch {
  list: string;
  paths: ReadonlySet<string>;
  /** After the presses before this one. */
  at: number;
  /** Set Action: nobody can tell for sure that it found them. */
  isMaybe: boolean;
  isDecision?: boolean;
  /** It repeats the decision of this message. */
  repeats?: number;
}

/** A "Skip now". */
interface Skip {
  list: string;
  paths: readonly string[];
  shownBefore: MarksShown;
  /** So many touches there were with this one. */
  touches: number;
}

/** The presses that a saved Undo may have taken back. */
interface Undone {
  presses: readonly TakenBack[];
}

/** What a saved press made of the marks. */
type Changes = ReadonlyMap<string, { from: DecisionValue; to: DecisionValue }>;

/** The groups that the last press changed, as the window showed them right after it. */
interface Shown {
  kind: Kind;
  list: string;
  at: number;
  groups: { handled: boolean; marks: [path: string, value: DecisionValue][] }[];
  /** An Undo says nothing about what it leaves as it is: these marks and handled states. */
  notAbout: ReadonlySet<string>;
}

interface Mark {
  list: string;
  path: string;
  value: DecisionValue;
  at: number;
}

interface LockRequest {
  locks: { file_path: string; locked: boolean }[];
}

interface MarkRequest {
  decisions: { file_path: string; decision: DecisionValue; locked?: boolean }[];
  /** Of a decision for a group. */
  file_paths?: string[];
  handled?: unknown;
}

/** Of what the list held when he opened it: before the first press. */
const BEFORE = -1;

const about = (paths: readonly string[], value: string) => `${value}: ${[...paths].sort()}`;

const groupsShown = (): Shown["groups"] =>
  useAppStore.getState().manifest.groups.map((g) => ({
    handled: g.handled ?? false,
    marks: g.items.map((row) => [row.file_path, row.user_decision]),
  }));

function kindOf(route: string, body: unknown): Kind {
  if (route === "/api/action/decide-group") return "group";
  if (route === "/api/action/bulk-decide") return "action";
  if (route !== "/api/decision") return "none";
  const { decisions, handled } = body as MarkRequest;
  const isUndo = handled !== undefined || decisions.some((d) => d.locked !== undefined);
  return isUndo ? "undo" : "mark";
}

export class PressWitness {
  readonly wrong: string[] = [];
  private presses: Seen[] = [];
  /** Per list: the presses up to this one have sent all they will. */
  private readonly sent = new Map<string, number>();
  private lastMarks: Mark[] = [];
  /** By list and file: the mark a press on that file set last. */
  private readonly lastSet = new Map<string, DecisionValue>();
  /** By list and file: the last press that marked it for delete, and that kept or skipped it. */
  private readonly ownDeletes = new Map<string, number>();
  private readonly lastKept = new Map<string, number>();
  private toldAt = -1;
  private lastShown: Shown | null = null;
  /** The files that the window showed on Skip when a decision for a group asked, until it
   *  is answered. One answer can bring the next question. */
  private readonly skippedWhenAsked = new Set<string>();
  /** Set Action shows nothing before its answer: the window is behind until then. */
  private setActionsOnTheirWay = 0;
  /** What each request changed in the file, and the presses that can have sent it. */
  private changes: { by: ReadonlySet<number>; changes: Changes }[] = [];
  /** By list: the press that the last saved request in it belongs to. */
  private readonly lastSaved = new Map<string, number>();
  /** The presses that can have sent the last request that was saved. */
  private lastSavedBy: readonly number[] = [];
  /** By the id of the message that offers the Undo: the press it takes back is one of these. */
  private readonly offers = new Map<number, readonly number[]>();
  private touches: Touch[] = [];
  private readonly skips: Skip[] = [];
  /** How many touches there were when a request was sent. */
  private readonly touchesThen = new WeakMap<object, number>();
  /** What a saved request made of the locks: the files it has locked, and opened. */
  private readonly lockChanges = new WeakMap<Changes, { set: string[]; opened: string[] }>();
  /** By list: the locks the user has set or opened himself. */
  private readonly ownLocks = new Set<string>();
  /** Files that another window has marked, or locked. This one cannot know. */
  private readonly elsewhere = new Set<string>();
  readonly lockedElsewhere = new Set<string>();
  private readonly brought = new BroughtMarks(this.wrong, this.elsewhere);
  private readonly clips: ClipWitness;
  private readonly executions: ExecuteWitness;
  readonly stop: () => void;

  constructor(server: FakeReviewServer) {
    this.clips = new ClipWitness(this.wrong, server.lists);
    this.executions = new ExecuteWitness(
      server.lists,
      (list, path) => this.elsewhere.has(`${list} ${path}`),
      this.isMarkedAlone
    );
    server.lists.forEach((list, name) => {
      const marked = list.rows.filter((row) => row.isVideo && row.decision === "delete");
      marked.forEach((row) => this.ownDeletes.set(`${name} ${row.path}`, BEFORE));
      this.watch(name, list);
    });
    server.onSent = (body) => void this.touchesThen.set(body, this.touches.length);
    server.onLost = (list) => this.brought.answerLost(list);
    this.stop = useAppStore.subscribe((now, before) => {
      this.brought.see(now, before);
      const says = [
        [now.manifest.error, before.manifest.error],
        [now.execute.lockConflict, before.execute.lockConflict],
        [now.toast?.kind === "undone" ? now.toast.id : null, before.toast?.id ?? null],
      ];
      if (says.some(([is, was]) => is !== null && is !== was)) this.toldAt = this.presses.length;
      // The message of a bulk write comes with its answer, and nothing else is sent to
      // its list before. When a toolbar mark's answer got lost, it comes after the next read.
      const { toast } = now;
      if (toast !== null && toast.id !== before.toast?.id && toast.kind.startsWith("bulk-")) {
        const open = now.manifest.path ?? "";
        const files = toast.snapshot.map((row) => row.file_path);
        const what = this.aboutMark(open, files, toast.decision ?? "");
        const marked = this.presses.map((press) => press.about).lastIndexOf(what);
        this.offers.set(toast.id, [this.lastSaved.get(open) ?? -1, marked]);
      }
    });
  }

  private aboutMark(list: string, paths: readonly string[], value: string): string {
    return about(this.clips.chosen(list, paths), value);
  }

  /** Any press at all, also one that is not told to `press`. */
  pressing(): void {
    this.messagesEnd();
    this.lastShown = null;
  }

  /** A press takes the messages of the ones before it off the screen. */
  messagesEnd(): void {
    this.brought.pressing();
  }

  /** A request goes a stage further. `isRead`: the window gets the list now. */
  travelling(isRead: boolean): void {
    this.brought.travelling(isRead);
  }

  readFails(list: string): void {
    this.brought.readFails(list);
  }

  /** Just before the press; a mark tells its own files. */
  touching(paths: readonly string[], also: Partial<Touch> = {}): void {
    const list = useAppStore.getState().manifest.path ?? "";
    const at = this.presses.length;
    this.touches.push({ list, paths: new Set(paths), at, isMaybe: false, ...also });
  }

  /** Just before "Skip now" on these files. */
  skipping(paths: readonly string[]): void {
    this.touching(paths);
    const { path, groups } = useAppStore.getState().manifest;
    const shownBefore = marksShown(groups);
    this.skips.push({ list: path ?? "", paths, shownBefore, touches: this.touches.length });
    this.photosHaveTheLastWord(path ?? "", paths);
    paths.forEach((one) => this.lastKept.set(`${path} ${one}`, this.presses.length));
  }

  /** He has marked this clip by itself, and has not kept or skipped that photo since. */
  private readonly isMarkedAlone = (list: string, clip: string, still: string): boolean => {
    const at = this.ownDeletes.get(`${list} ${clip}`);
    return at !== undefined && at >= (this.lastKept.get(`${list} ${still}`) ?? BEFORE);
  };

  /** Of a clip that he marked by himself before, a press on its photo says what it does. */
  private photosHaveTheLastWord(list: string, paths: readonly string[]): void {
    const along = paths.flatMap((path) => this.clips.clipsOf(list, path));
    this.lastMarks = this.lastMarks.filter(
      (mark) => mark.list !== list || !along.includes(mark.path)
    );
  }

  markedElsewhere(list: string, path: string): void {
    this.elsewhere.add(`${list} ${path}`);
  }

  /** He locks these files himself, or opens them. */
  locking(paths: readonly string[], locked: boolean): void {
    this.touching(paths);
    this.ownLocks.add(`${useAppStore.getState().manifest.path} ${about(paths, `${locked}`)}`);
  }

  /**
   * The user presses; `marks`: these files get this value. `left`: files that he has chosen
   * too, and that are left for their lock.
   * @param agreed locks that he has agreed to open
   */
  press<T>(
    kind: Kind,
    run: () => T,
    marks?: { paths: readonly string[]; value: DecisionValue; left?: readonly string[] },
    agreed: readonly string[] = []
  ): T {
    const list = useAppStore.getState().manifest.path ?? "";
    const at = this.presses.length;
    const left = marks?.left ?? [];
    const chosen = marks && [...marks.paths, ...left];
    const isDelete = marks?.value === "delete";
    // Delete goes by the photo: a clip stays with one that is left for its lock.
    const withLocked = new Set(isDelete ? this.clips.followers(list, marks.paths, left) : []);
    const pressed = marks && marks.paths.filter((path) => !withLocked.has(path));
    // A clip that he marks together with its photo goes with it: he pressed on the photo.
    const along = new Set(isDelete ? this.clips.followers(list, marks.paths, chosen) : []);
    if (pressed !== undefined) this.touching(pressed.filter((path) => !along.has(path)));
    const named = chosen ?? (kind === "group" ? deletesShown() : []);
    const { groupDecision: decided, toast, execute, manifest } = useAppStore.getState();
    const shownBefore = marksShown(manifest.groups);
    this.presses.push({
      kind: "none",
      list,
      about: "",
      named,
      left,
      shownBefore,
      isExecuting: execute.executeRunning,
      deletes: new Set(),
      agreed,
    });
    const isAboutGroup = toast === null || !toast.kind.startsWith("bulk-");
    const offer = isAboutGroup ? decided?.id : toast.id;
    const takesBack = kind === "undo" && offer !== undefined ? this.offers.get(offer) : undefined;
    const before = new Set(groupsShown().map((g) => JSON.stringify(g)));
    const asNow = () =>
      groupsShown().flatMap((g) =>
        g.marks.flatMap(([path, value]) => [
          { about: path, is: value },
          { about: `handled ${path}`, is: g.handled },
        ])
      );
    const allBefore = new Map(asNow().map((one) => [one.about, one.is]));
    const result = run();
    const asked = useAppStore.getState().execute.lockConflict;
    // A press that asks at once has sent nothing; its answer is a press of its own.
    const hasAsked = asked !== null && asked !== execute.lockConflict;
    const now = useAppStore.getState();
    // "Done as marked" saves the marks that it was pressed on, and moves no clip.
    const isAsMarked = kind === "group" && now.groupDecision?.source === "as-marked";
    const shownThen = [...named, ...(isAsMarked ? this.markedAtTheQuestion(list, at) : [])];
    if (kind === "group" && !hasAsked) {
      groupsShown().forEach((g) => this.checkOneIsKept(g.marks, shownThen, "on the screen"));
    }
    if (!hasAsked && !isAsMarked && (kind === "mark" || kind === "group")) {
      const { groups } = now.manifest;
      const about = chosen === undefined ? null : { named: chosen, left };
      // Execute skips the files on Skip for good: a delete mark can come too late for one,
      // so its clip may stay. And the answer to a question is for the marks it was about.
      const mayBeLate = (path: string) =>
        (execute.executeRunning && shownBefore.get(path) === "ignore") ||
        (kind === "group" && this.skippedWhenAsked.has(path));
      this.clips.pressed(manifest.groups, groups, about, mayBeLate);
    }
    if (kind === "group" && !hasAsked) this.skippedWhenAsked.clear();
    if (kind === "group" && hasAsked) {
      shownBefore.forEach((mark, path) => mark === "ignore" && this.skippedWhenAsked.add(path));
    }
    this.presses[at] = {
      kind: hasAsked ? "none" : kind,
      list,
      about: marks && pressed ? this.aboutMark(list, pressed, marks.value) : "",
      named,
      left,
      shownBefore,
      isExecuting: execute.executeRunning,
      deletes: new Set(deletesShown()),
      offer,
      takesBack,
      agreed,
      isAsMarked,
      shownThen,
    };
    const isOver = () => void (this.presses[at] = { ...this.presses[at], isOver: true });
    if (result instanceof Promise) result.then(isOver, isOver);
    const { groupDecision } = useAppStore.getState();
    if (kind === "group" && groupDecision?.id === decided?.id) {
      this.touches
        .filter((one) => one.at === at)
        .forEach((one) => (one.repeats = decided?.id));
    }
    if (kind === "group" && groupDecision !== null && groupDecision.id !== decided?.id) {
      this.offers.set(groupDecision.id, [at]);
    }
    if (kind === "action") {
      this.setActionsOnTheirWay += 1;
      const finished = () => void (this.setActionsOnTheirWay -= 1);
      Promise.resolve(result).then(finished, finished);
    }
    if ((kind === "group" || kind === "undo") && this.setActionsOnTheirWay === 0) {
      const groups = groupsShown().filter((g) => !before.has(JSON.stringify(g)));
      const others = asNow().filter((one) => allBefore.get(one.about) === one.is);
      this.lastShown = {
        kind,
        list,
        at,
        groups,
        notAbout: new Set(kind === "undo" ? others.map((one) => one.about) : []),
      };
    }
    if (marks === undefined) {
      // What else it touches is not known here: only the marks after it count.
      this.lastMarks = this.lastMarks.filter((mark) => mark.list !== list);
      return result;
    }
    // Whether a clip goes that he has chosen with its photo, the photo says. One that he
    // keeps or skips is kept or skipped, whatever becomes of its photo.
    const byThemselves = marks.paths.filter((path) => !along.has(path));
    byThemselves.forEach((path) => {
      this.lastSet.set(`${list} ${path}`, marks.value);
      if (marks.value === "delete") this.ownDeletes.set(`${list} ${path}`, at);
      else this.lastKept.set(`${list} ${path}`, at);
    });
    this.photosHaveTheLastWord(list, marks.paths);
    const isSame = (mark: Mark) => mark.list === list && marks.paths.includes(mark.path);
    this.lastMarks = [
      ...this.lastMarks.filter((mark) => !isSame(mark)),
      ...byThemselves.map((path) => ({ list, path, value: marks.value, at })),
    ];
    return result;
  }

  /**
   * "Done as marked" can ask about a lock when its answer comes, and a mark that was not
   * saved is off the screen by then. The yes is for the marks that it was pressed on: these,
   * without the files that he has pressed something on in between.
   */
  private markedAtTheQuestion(list: string, at: number): string[] {
    const asked = this.presses
      .slice(0, at)
      .map((press) => press.list === list && press.isAsMarked === true)
      .lastIndexOf(true);
    if (asked < 0) return [];
    // The last touch is the one of this press.
    const since = this.touches.slice(0, -1).filter((one) => one.list === list && one.at > asked);
    const isPressed = (path: string) => since.some((one) => one.paths.has(path));
    return [...this.presses[asked].deletes].filter((path) => !isPressed(path));
  }

  /** @param before what the window showed as marked for delete before the press */
  private checkOneIsKept(
    marks: readonly [path: string, value: DecisionValue][],
    before: readonly string[],
    where: string
  ): void {
    if (marks.some(([path, value]) => value !== "delete" || this.isElsewhere(path))) return;
    if (marks.every(([path]) => before.includes(path))) return;
    const files = marks.map(([path]) => path).join(" ");
    this.wrong.push(`one press on a group left every file marked for delete, ${where}: ${files}`);
  }

  private isElsewhere(path: string): boolean {
    return [...this.elsewhere].some((one) => one.endsWith(` ${path}`));
  }

  /** All answers are here: is every mark in its file, or told as not saved? */
  checkTold(server: FakeReviewServer): void {
    this.brought.check();
    for (const { list, path, value, at } of this.lastMarks) {
      const row = server.lists.get(list)!.rows.find((r) => r.path === path)!;
      if (this.elsewhere.has(`${list} ${path}`)) continue;
      if (row.outcome !== "" || row.decision === value || this.toldAt >= at) continue;
      this.wrong.push(`${path} is "${row.decision}", not "${value}", and nobody said so`);
    }
    this.checkLastPress(server);
    // As if he pressed Execute now.
    server.lists.forEach((list, name) => {
      this.wrong.push(...this.executions.executing(name, list, null));
    });
  }

  /** The last press was about a group, or an Undo: is all it showed in the file, or told? */
  private checkLastPress(server: FakeReviewServer): void {
    if (this.lastShown === null || this.toldAt >= this.lastShown.at) return;
    const { kind, list, groups, notAbout } = this.lastShown;
    const { rows, handled } = server.lists.get(list)!;
    for (const shown of groups) {
      for (const [path, value] of shown.marks) {
        const row = rows.find((r) => r.path === path)!;
        if (row.outcome !== "" || this.elsewhere.has(`${list} ${path}`)) continue;
        // His own Skip or Keep from before, whose answer got lost: it is in the file
        // after all, and the press after it leaves these marks alone. A decision that
        // showed a delete mark does not.
        const isHisOwn = row.decision === this.lastSet.get(`${list} ${path}`);
        const isLeft = kind === "undo" || value !== "delete";
        if (isHisOwn && row.decision !== "delete" && isLeft) continue;
        // A Skip of its photo was on its way, and has freed the clip.
        const isOfSkipped = rows.some(
          (one) => one.outcome === "ignored" && this.clips.clipsOf(list, one.path).includes(path)
        );
        if (isOfSkipped && value === "delete" && row.decision === "") continue;
        if (row.decision !== value) {
          if (notAbout.has(path)) continue;
          this.wrong.push(`the last press showed ${path} as "${value}", and nobody said it is not`);
        } else if (handled.has(row.group) !== shown.handled && !notAbout.has(`handled ${path}`)) {
          this.wrong.push(`the last press showed ${path} as handled: ${shown.handled}`);
        }
      }
    }
  }

  /** Nothing in a request to lock says whether it is an Undo: his own are known. */
  private isUndoOfLock(name: string, route: string, body: unknown): boolean {
    if (route !== "/api/lock") return false;
    const { locks } = body as LockRequest;
    const what = about(locks.map((lock) => lock.file_path), `${locks[0].locked}`);
    return !this.ownLocks.has(`${name} ${what}`);
  }

  private watch(name: string, list: SavedList): void {
    const answer = list.answer.bind(list);
    list.answer = (route, body) => {
      const before = new Map(list.rows.map((r) => [r.path, r.decision]));
      const wasLocked = new Set(list.rows.filter((r) => r.locked).map((r) => r.path));
      const wasInReview = new Set(list.rows.filter((r) => r.outcome === "").map((r) => r.path));
      this.brought.isAsked();
      const { scope_paths: scope = null } = body as Partial<ExecuteRequest>;
      const executed =
        route === "/api/execute" ? this.executions.executing(name, list, scope) : [];
      const isPlanned = (r: SavedList["rows"][0]) =>
        r.outcome === "" && r.decision === "delete" && (scope?.includes(r.path) ?? true);
      const pathsIn = (test: (row: SavedList["rows"][0]) => boolean) =>
        new Set(list.rows.filter(test).map((r) => r.path));
      const planned = pathsIn(isPlanned);
      const deletedBefore = pathsIn((r) => r.outcome === "deleted");
      const wasMarked = pathsIn((r) => r.outcome === "" && r.decision === "delete");
      const said = answer(route, body); // Throws when it is refused.
      this.wrong.push(...executed);
      if (route === "/api/execute") {
        this.wrong.push(...this.executions.executed(list, planned, deletedBefore));
      }
      const changes: Changes = new Map(
        list.rows
          .filter((r) => r.decision !== before.get(r.path))
          .map((r) => [r.path, { from: before.get(r.path)!, to: r.decision }])
      );
      const pathsWhere = (test: (row: SavedList["rows"][0]) => boolean) =>
        list.rows.filter(test).map((r) => r.path);
      this.lockChanges.set(changes, {
        set: pathsWhere((r) => r.locked && !wasLocked.has(r.path)),
        opened: pathsWhere((r) => !r.locked && wasLocked.has(r.path)),
      });
      const isLock = this.isUndoOfLock(name, route, body);
      const kind = isLock ? "undo" : kindOf(route, body);
      if (kind !== "none") {
        // Also those that it marks once more: an answer to this one tells them as well.
        const { decisions = [], file_paths = [] } = body as Partial<MarkRequest>;
        const what =
          kind === "mark"
            ? this.aboutMark(name, decisions.map((d) => d.file_path), decisions[0].decision)
            : "";
        const named = new Set([...file_paths, ...decisions.map((d) => d.file_path), ...changes.keys()]);
        const marked = list.rows.filter((r) => named.has(r.path) && r.decision === "delete");
        this.brought.saved(name, kind, [...named], marked.map((r) => r.path));
        this.saved(name, kind, what, changes);
        if (kind === "mark" || kind === "group") {
          const by = this.lastSavedBy.map((i) => this.presses[i]);
          if (kind === "group" && by.length > 0) {
            const marks = list.rows
              .filter((r) => file_paths.includes(r.path))
              .map((r) => [r.path, r.decision] as [string, DecisionValue]);
            const named = by.flatMap((one) => one.named);
            const shownThen = by.flatMap((one) => one.shownThen ?? one.named);
            this.checkOneIsKept(marks, shownThen, "in the file");
            list.view().flatMap((g) => g.items)
              .filter((row) => file_paths.includes(row.file_path) && !named.includes(row.file_path))
              .filter((row) => row.suggestion === "keep" && row.user_decision === "delete")
              .filter(() => !by.some((one) => one.isAsMarked))
              .forEach(({ file_path: path }) =>
                this.wrong.push(`Keep best marked ${path}, the best of the files in its group`)
              );
          }
          this.clips.saved(
            name,
            before,
            kind === "mark" ? by : by.map(({ named }) => ({ named: [], left: named, isGroup: true })),
            (path) => this.elsewhere.has(`${name} ${path}`),
            (path) => by.every((one) => one.deletes.has(path) && !this.mayBeLate(one, path))
          );
        }
      }
      const undone: Undone | undefined =
        kind === "undo" && !isLock
          ? this.undoneBy(name, body as MarkRequest & object)
          : route === "/api/restore"
            ? this.restoredBy(name, body as { file_paths: string[] })
            : undefined;
      if (route !== "/api/manifest" && route !== "/api/lock") {
        const isLetStay = (r: SavedList["rows"][0]) =>
          r.outcome === "" &&
          r.decision !== "delete" &&
          (wasMarked.has(r.path) || !wasInReview.has(r.path));
        const press = undone
          ? { takesBack: undone.presses, isGroup: false, chosen: [], kept: pathsWhere(isLetStay) }
          : this.savedPress(name, route, body, said);
        this.executions.saved(name, list, { locked: wasLocked, marked: wasMarked }, press);
      }
      if (undone !== undefined) {
        const isNow = (r: SavedList["rows"][0]) => r.outcome === "" && r.decision === "delete";
        const marked = pathsWhere((r) => isNow(r) && !wasMarked.has(r.path));
        this.clips.undone(name, marked, undone.presses, (path) =>
          this.elsewhere.has(`${name} ${path}`)
        );
      }
      return said;
    };
  }

  /** Execute was at work, and could skip the photo of this clip for good: the clip may stay. */
  private mayBeLate({ list, named, shownBefore, isExecuting }: Seen, clip: string): boolean {
    const onSkip = named.filter((path) => shownBefore.get(path) === "ignore");
    return isExecuting && onSkip.some((path) => this.clips.clipsOf(list, path).includes(clip));
  }

  private savedPress(list: string, route: string, body: unknown, said: unknown): SavedPress {
    const kind = kindOf(route, body);
    const { file_paths = [], action, decisions = [] } = body as Partial<
      MarkRequest & { action: string }
    >;
    const press = { isGroup: kind === "group", chosen: [], kept: [] };
    if (route === "/api/remove") return { ...press, kept: file_paths };
    if (kind === "mark") {
      const chosen = this.lastSavedBy.flatMap((i) => {
        const { named, left } = this.presses[i];
        const followers = this.clips.followers(list, named);
        // What he has left for its lock is his own choice, also when it is open by now.
        return named.filter((path) => left.includes(path) || !followers.includes(path));
      });
      const kept = decisions.filter((d) => d.decision !== "delete").map((d) => d.file_path);
      return { ...press, chosen, kept };
    }
    if (kind === "group") {
      const by = this.lastSavedBy.map((i) => this.presses[i].shownBefore);
      return { ...press, wasShownMarked: (path) => by.some((was) => was.get(path) === "delete") };
    }
    if (kind !== "action") return press;
    const { affected_paths: found } = said as { affected_paths: string[] };
    if (action === "" || action === "__ignore__") {
      const value = action === "" ? "" : "ignore";
      found.forEach((path) => this.lastSet.set(`${list} ${path}`, value));
      return { ...press, kept: found };
    }
    const followers = this.clips.followers(list, found);
    return { ...press, chosen: found.filter((path) => !followers.includes(path)) };
  }

  /** An Undo was saved: did it leave alone what was pressed after its action? */
  private undoneBy(list: string, body: MarkRequest & object): Undone {
    const touches = this.touches.slice(0, this.touchesThen.get(body));
    const isOff = ({ offer, takesBack }: Seen, at: number, path: string, isDelete: boolean) =>
      takesBack !== undefined &&
      touches.some(
        (one) =>
          one.list === list &&
          one.paths.has(path) &&
          one.at > Math.max(...takesBack) &&
          (isDelete || !(one.isMaybe || (one.isDecision && one.at > at))) &&
          (one.repeats === undefined || one.repeats !== offer)
      );
    const undos = this.lastSavedBy;
    const isPressed = (path: string, isDelete: boolean) =>
      undos.length > 0 && undos.every((i) => isOff(this.presses[i], i, path, isDelete));
    const actions = undos.flatMap((i) => this.presses[i].takesBack ?? []).filter((i) => i >= 0);
    for (const { file_path: path, decision } of body.decisions) {
      if (!isPressed(path, decision === "delete")) continue;
      // The clip of a photo that it lets stay loses its delete mark, whoever has set it.
      if (decision === "" && this.clips.isClip(list, path)) continue;
      this.wrong.push(`an Undo set ${path}, which the user had pressed something on since`);
    }
    return {
      presses: actions.map((i) => ({
        shownBefore: this.presses[i].shownBefore,
        isPressed: (path) => isPressed(path, true),
        isSurelyPressed: (path) => isPressed(path, false),
      })),
    };
  }

  /** The Undo of a Skip was saved. */
  private restoredBy(list: string, body: { file_paths: string[] }): Undone {
    const touches = this.touches.slice(0, this.touchesThen.get(body));
    const skips = this.skips.filter(
      (skip) => skip.list === list && skip.paths.some((path) => body.file_paths.includes(path))
    );
    return {
      presses: skips.map(({ shownBefore, touches: from }) => {
        const isPressed = (path: string) =>
          touches.slice(from).some((one) => one.list === list && one.paths.has(path) && !one.isMaybe);
        return { shownBefore, isPressed, isSurelyPressed: isPressed };
      }),
    };
  }

  private saved(list: string, kind: Kind, what: string, changes: Changes): void {
    const marked = [...changes].filter(([, { to }]) => to === "delete").map(([path]) => path);
    const from = this.sent.get(list) ?? 0;
    const canBe = (press: Seen, i: number) =>
      i >= from &&
      press.isOver !== true &&
      press.list === list &&
      press.kind === kind &&
      (kind !== "mark" || press.about === what) &&
      (kind === "action" || marked.every((path) => press.deletes.has(path)));
    const by = this.presses.flatMap((press, i) => (canBe(press, i) ? [i] : []));
    const at = by[0] ?? -1;
    this.lastSavedBy = by;
    if (at < 0) {
      this.wrong.push(`no press since the last one saved wanted ${kind} ${what} ${marked}`);
      return;
    }
    this.sent.set(list, at + 1);
    this.changes.push({ by: new Set(by), changes });
    this.lastSaved.set(list, at);
    if (kind !== "undo") return;
    const { takesBack = [] } = this.presses[at];
    const ownOf = (presses: readonly number[]) =>
      this.changes.filter((saved) => presses.some((press) => saved.by.has(press)));
    const own = ownOf(takesBack);
    // An older Undo that has nothing to send can still be on its way: any of them may be it.
    const maybeOwn = ownOf(by.flatMap((press) => this.presses[press].takesBack ?? []));
    const mayOpen = new Set([
      ...by.flatMap((press) => this.presses[press].agreed),
      ...maybeOwn.flatMap((one) => this.lockChanges.get(one.changes)!.set),
    ]);
    for (const path of this.lockChanges.get(changes)!.opened) {
      if (mayOpen.has(path) || this.lockedElsewhere.has(`${list} ${path}`)) continue;
      this.wrong.push(`an Undo opened the lock of ${path}, which its own action had not set`);
    }
    for (const path of marked) {
      const isOwn = own.some((saved) => {
        const made = saved.changes.get(path);
        return made?.from === "delete" && made.to === changes.get(path)!.from;
      });
      if (isOwn || this.elsewhere.has(`${list} ${path}`)) continue;
      this.wrong.push(`an Undo marked ${path} for delete, which its own action had not changed`);
    }
  }
}
