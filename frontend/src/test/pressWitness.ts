// Watches a user of the store and the list files, and knows nothing about how the
// store works. These must hold whatever is refused, fails or comes late:
//
//   - A file gets a delete mark only from a press that showed it as marked for
//     delete, each press writes at most once, and never after a newer one.
//   - An Undo brings a delete mark back only on a file that its own action had
//     changed, and only while the file holds what that action made of it.
//   - An Undo names no file that the user has pressed something on after its action,
//     up to the moment it is sent: a mark, a lock, a Skip, or a decision for the group,
//     also when it changed nothing or failed. After Set Action, and after a decision
//     for the group that builds on what the Undo showed, it is only sure that no
//     delete mark comes back.
//   - A mark that the user set last and that is not in the file has been told. So
//     has a decision about a group, or an Undo, when it was the last press.
//   - A delete mark that a read of the list brings to the screen, after a read that
//     failed, has a message next to it, or the Undo of what made it.

import type { DecisionValue } from "../api/types";
import type { AppStore } from "../store/types";
import { useAppStore } from "../store/useAppStore";
import type { FakeReviewServer, SavedList } from "./fakeReviewServer";

/** What kind of press can have sent a request. */
type Kind = "mark" | "undo" | "group" | "action" | "none";

interface Seen {
  kind: Kind;
  list: string;
  /** Of a mark: its files and value. */
  about: string;
  /** What the window showed as marked for delete right after the press. */
  deletes: ReadonlySet<string>;
  /** Of an Undo: the message it belongs to; the press it takes back is one of these. */
  offer?: number;
  takesBack?: readonly number[];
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

interface MarkRequest {
  decisions: { file_path: string; decision: DecisionValue; locked?: boolean }[];
  handled?: unknown;
}

const about = (paths: readonly string[], value: string) => `${value}: ${[...paths].sort()}`;

const groupsShown = (): Shown["groups"] =>
  useAppStore.getState().manifest.groups.map((g) => ({
    handled: g.handled ?? false,
    marks: g.items.map((row) => [row.file_path, row.user_decision]),
  }));

const deletesShown = ({ manifest } = useAppStore.getState()) =>
  manifest.groups
    .flatMap((g) => g.items)
    .filter((row) => row.user_decision === "delete")
    .map((row) => row.file_path);

function kindOf(route: string, body: unknown): [Kind, string] {
  if (route === "/api/action/decide-group") return ["group", ""];
  if (route === "/api/action/bulk-decide") return ["action", ""];
  if (route !== "/api/decision") return ["none", ""];
  const { decisions, handled } = body as MarkRequest;
  if (handled !== undefined || decisions.some((d) => d.locked !== undefined)) return ["undo", ""];
  return ["mark", about(decisions.map((d) => d.file_path), decisions[0].decision)];
}

export class PressWitness {
  readonly wrong: string[] = [];
  private presses: Seen[] = [];
  /** Per list: the presses up to this one have sent all they will. */
  private readonly sent = new Map<string, number>();
  private lastMarks: Mark[] = [];
  /** By list and file: the mark a press on that file set last. */
  private readonly lastSet = new Map<string, DecisionValue>();
  private toldAt = -1;
  private lastShown: Shown | null = null;
  /** Set Action shows nothing before its answer: the window is behind until then. */
  private setActionsOnTheirWay = 0;
  /** What each request changed in the file, and the presses that can have sent it. */
  private changes: { by: ReadonlySet<number>; changes: Changes }[] = [];
  private lastSaved = -1;
  /** The presses that can have sent the last request that was saved. */
  private lastSavedBy: readonly number[] = [];
  /** By the id of the message that offers the Undo: the press it takes back is one of these. */
  private readonly offers = new Map<number, readonly number[]>();
  private touches: Touch[] = [];
  /** How many touches there were when a request was sent. */
  private readonly touchesThen = new WeakMap<object, number>();
  /** By list: how many reads of it have failed. */
  private readonly failedReads = new Map<string, number>();
  /** By list and file: that number when the window showed its delete mark last. */
  private readonly lastDelete = new Map<string, number>();
  /** The delete marks that the read which has just been answered has brought. */
  private broughtByRead: string[] | null = null;
  private toastThen: number | undefined;
  /** Files that another window has marked. This one cannot know. */
  private readonly elsewhere = new Set<string>();
  readonly stop: () => void;

  constructor(server: FakeReviewServer) {
    server.lists.forEach((list, name) => this.watch(name, list));
    server.onSent = (body) => void this.touchesThen.set(body, this.touches.length);
    this.stop = useAppStore.subscribe((now, before) => {
      if (now.manifest.groups !== before.manifest.groups) this.seeDeletes(now, before);
      const says = [
        [now.manifest.error, before.manifest.error],
        [now.execute.lockConflict, before.execute.lockConflict],
        [now.toast?.kind === "undone" ? now.toast.id : null, before.toast?.id ?? null],
      ];
      if (says.some(([is, was]) => is !== null && is !== was)) this.toldAt = this.presses.length;
      // The message of a bulk write comes with its answer, and nothing else is sent
      // before. When a toolbar mark's answer got lost, it comes after the next read.
      const { toast } = now;
      if (toast !== null && toast.id !== before.toast?.id && toast.kind.startsWith("bulk-")) {
        const what = about(toast.snapshot.map((row) => row.file_path), toast.decision ?? "");
        const marked = this.presses.map((press) => press.about).lastIndexOf(what);
        this.offers.set(toast.id, [this.lastSaved, marked]);
      }
    });
  }

  /** Any press at all, also one that is not told to `press`. */
  pressing(): void {
    this.checkBrought();
    this.lastShown = null;
  }

  /** A request goes a stage further. `isRead`: the window gets the list now. */
  travelling(isRead: boolean): void {
    this.checkBrought();
    this.broughtByRead = isRead ? [] : null;
    this.toastThen = useAppStore.getState().toast?.id;
  }

  readFails(list: string): void {
    this.failedReads.set(list, (this.failedReads.get(list) ?? 0) + 1);
  }

  private seeDeletes(now: AppStore, before: AppStore): void {
    const list = now.manifest.path ?? "";
    const failed = this.failedReads.get(list) ?? 0;
    const isOpened = before.manifest.loading && !now.manifest.loading;
    const inList = new Set(before.manifest.groups.flatMap((g) => g.items.map((r) => r.file_path)));
    const wasShown = new Set(deletesShown(before));
    wasShown.forEach((path) => this.lastDelete.set(`${list} ${path}`, failed));
    for (const path of deletesShown(now)) {
      const key = `${list} ${path}`;
      const isNew = !isOpened && inList.has(path) && !wasShown.has(path);
      const isLate = this.lastDelete.get(key) !== failed;
      if (isNew && isLate && !this.elsewhere.has(key)) this.broughtByRead?.push(path);
    }
  }

  /** What the last read has brought is explained by now, for nobody has pressed since. */
  private checkBrought(): void {
    const { manifest, toast, groupDecision, execute } = useAppStore.getState();
    const isAboutGroup = toast !== null && toast.groupNumber !== null && toast.kind !== "undone";
    const decided = isAboutGroup ? groupDecision?.after : undefined;
    const undoable = new Set(
      [...(toast?.snapshot ?? []), ...(decided ?? [])].map((row) => row.file_path)
    );
    const isUndone = toast?.kind === "undone" && toast.id !== this.toastThen;
    const isTold = manifest.error !== null || execute.lockConflict !== null || isUndone;
    for (const path of isTold ? [] : (this.broughtByRead ?? [])) {
      if (undoable.has(path)) continue;
      this.wrong.push(`a delete mark came up on ${path}, without a message or an Undo`);
    }
    this.broughtByRead = null;
  }

  /** Just before the press; a mark tells its own files. */
  touching(paths: readonly string[], also: Partial<Touch> = {}): void {
    const list = useAppStore.getState().manifest.path ?? "";
    const at = this.presses.length;
    this.touches.push({ list, paths: new Set(paths), at, isMaybe: false, ...also });
  }

  markedElsewhere(list: string, path: string): void {
    this.elsewhere.add(`${list} ${path}`);
  }

  /** The user presses; `marks`: these files get this value. */
  press<T>(kind: Kind, run: () => T, marks?: { paths: readonly string[]; value: DecisionValue }): T {
    const list = useAppStore.getState().manifest.path ?? "";
    const at = this.presses.length;
    if (marks !== undefined) this.touching(marks.paths);
    this.presses.push({ kind: "none", list, about: "", deletes: new Set() });
    const { groupDecision: decided, toast, execute } = useAppStore.getState();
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
    this.presses[at] = {
      kind: hasAsked ? "none" : kind,
      list,
      about: marks ? about(marks.paths, marks.value) : "",
      deletes: new Set(deletesShown()),
      offer,
      takesBack,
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
    marks.paths.forEach((path) => this.lastSet.set(`${list} ${path}`, marks.value));
    const isSame = (mark: Mark) => mark.list === list && marks.paths.includes(mark.path);
    this.lastMarks = [
      ...this.lastMarks.filter((mark) => !isSame(mark)),
      ...marks.paths.map((path) => ({ list, path, value: marks.value, at })),
    ];
    return result;
  }

  /** All answers are here: is every mark in its file, or told as not saved? */
  checkTold(server: FakeReviewServer): void {
    this.checkBrought();
    for (const { list, path, value, at } of this.lastMarks) {
      const row = server.lists.get(list)!.rows.find((r) => r.path === path)!;
      if (this.elsewhere.has(`${list} ${path}`)) continue;
      if (row.outcome !== "" || row.decision === value || this.toldAt >= at) continue;
      this.wrong.push(`${path} is "${row.decision}", not "${value}", and nobody said so`);
    }
    this.checkLastPress(server);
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
        if (row.decision !== value) {
          if (notAbout.has(path)) continue;
          this.wrong.push(`the last press showed ${path} as "${value}", and nobody said it is not`);
        } else if (handled.has(row.group) !== shown.handled && !notAbout.has(`handled ${path}`)) {
          this.wrong.push(`the last press showed ${path} as handled: ${shown.handled}`);
        }
      }
    }
  }

  private watch(name: string, list: SavedList): void {
    const answer = list.answer.bind(list);
    list.answer = (route, body) => {
      const before = new Map(list.rows.map((r) => [r.path, r.decision]));
      const said = answer(route, body); // Throws when it is refused.
      const changes: Changes = new Map(
        list.rows
          .filter((r) => r.decision !== before.get(r.path))
          .map((r) => [r.path, { from: before.get(r.path)!, to: r.decision }])
      );
      const [kind, what] = kindOf(route, body);
      if (kind !== "none") this.saved(name, kind, what, changes);
      if (kind === "undo") this.checkTouched(name, body as MarkRequest & object);
      return said;
    };
  }

  /** An Undo was saved: did it leave alone what was pressed after its action? */
  private checkTouched(list: string, body: MarkRequest & object): void {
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
    for (const { file_path: path, decision } of body.decisions) {
      if (undos.length === 0 || !undos.every((i) => isOff(this.presses[i], i, path, decision === "delete"))) continue;
      this.wrong.push(`an Undo set ${path}, which the user had pressed something on since`);
    }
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
    this.lastSaved = at;
    if (kind !== "undo") return;
    const { takesBack = [] } = this.presses[at];
    const own = this.changes.filter((saved) => takesBack.some((press) => saved.by.has(press)));
    for (const path of marked) {
      const isOwn = own.some((saved) => {
        const made = saved.changes.get(path);
        return made?.from === "delete" && made.to === changes.get(path)!.from;
      });
      if (isOwn || this.failedReads.size > 0 || this.elsewhere.has(`${list} ${path}`)) continue;
      this.wrong.push(`an Undo marked ${path} for delete, which its own action had not changed`);
    }
  }
}
