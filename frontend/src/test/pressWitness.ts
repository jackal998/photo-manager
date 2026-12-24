// Watches a user of the store and the list files, and knows nothing about how the
// store works. Two things must hold whatever is refused, fails or comes late:
//
//   - A file gets a delete mark only from a press that showed it as marked for
//     delete, each press writes at most once, and never after a newer one.
//   - A mark that the user set last and that is not in the file has been told.

import type { DecisionValue } from "../api/types";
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

const deletesShown = () =>
  useAppStore
    .getState()
    .manifest.groups.flatMap((g) => g.items)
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
  private toldAt = -1;
  readonly stop: () => void;

  constructor(server: FakeReviewServer) {
    server.lists.forEach((list, name) => this.watch(name, list));
    this.stop = useAppStore.subscribe((now, before) => {
      const says = [
        [now.manifest.error, before.manifest.error],
        [now.execute.lockConflict, before.execute.lockConflict],
      ];
      if (says.some(([is, was]) => is !== null && is !== was)) this.toldAt = this.presses.length;
    });
  }

  /** The user presses; `marks`: these files get this value. */
  press<T>(kind: Kind, run: () => T, marks?: { paths: readonly string[]; value: DecisionValue }): T {
    const list = useAppStore.getState().manifest.path ?? "";
    const at = this.presses.length;
    this.presses.push({ kind: "none", list, about: "", deletes: new Set() });
    const result = run();
    this.presses[at] = {
      kind,
      list,
      about: marks ? about(marks.paths, marks.value) : "",
      deletes: new Set(deletesShown()),
    };
    if (marks === undefined) {
      // What else it touches is not known here: only the marks after it count.
      this.lastMarks = this.lastMarks.filter((mark) => mark.list !== list);
      return result;
    }
    const isSame = (mark: Mark) => mark.list === list && marks.paths.includes(mark.path);
    this.lastMarks = [
      ...this.lastMarks.filter((mark) => !isSame(mark)),
      ...marks.paths.map((path) => ({ list, path, value: marks.value, at })),
    ];
    return result;
  }

  /** All answers are here: is every mark in its file, or told as not saved? */
  checkTold(server: FakeReviewServer): void {
    for (const { list, path, value, at } of this.lastMarks) {
      const row = server.lists.get(list)!.rows.find((r) => r.path === path)!;
      if (row.outcome !== "" || row.decision === value || this.toldAt >= at) continue;
      this.wrong.push(`${path} is "${row.decision}", not "${value}", and nobody said so`);
    }
  }

  private watch(name: string, list: SavedList): void {
    const answer = list.answer.bind(list);
    list.answer = (route, body) => {
      const before = new Set(list.rows.filter((r) => r.decision === "delete").map((r) => r.path));
      const said = answer(route, body); // Throws when it is refused.
      const marked = list.rows.filter((r) => r.decision === "delete" && !before.has(r.path));
      const [kind, what] = kindOf(route, body);
      if (kind !== "none") this.saved(name, kind, what, marked.map((r) => r.path));
      return said;
    };
  }

  private saved(list: string, kind: Kind, what: string, marked: readonly string[]): void {
    const from = this.sent.get(list) ?? 0;
    const at = this.presses.findIndex(
      (press, i) =>
        i >= from &&
        press.list === list &&
        press.kind === kind &&
        (kind !== "mark" || press.about === what) &&
        (kind === "action" || marked.every((path) => press.deletes.has(path)))
    );
    if (at < 0) this.wrong.push(`no press since the last one saved wanted ${kind} ${what} ${marked}`);
    else this.sent.set(list, at + 1);
  }
}
