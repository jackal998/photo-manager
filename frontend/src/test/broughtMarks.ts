// The delete marks that a read of the list brings to the screen after something went
// wrong: none may come up without a word. For pressWitness.ts.

import type { AppStore } from "../store/types";
import { useAppStore } from "../store/useAppStore";

/** What kind of press can have sent a request. */
export type Kind = "mark" | "undo" | "group" | "action" | "none";

/** How a message names a press; a group is named by its number. */
const TOLD_AS = { mark: "\\d+ files?", undo: "Undo", action: "Set Action", group: "", none: "" };

export const deletesShown = ({ manifest } = useAppStore.getState()) =>
  manifest.groups
    .flatMap((g) => g.items)
    .filter((row) => row.user_decision === "delete")
    .map((row) => row.file_path);

const groupOf = ({ manifest }: AppStore, path: string) =>
  manifest.groups.find((g) => g.items.some((row) => row.file_path === path));

export class BroughtMarks {
  /** By list: how many reads of it have failed. */
  private readonly failedReads = new Map<string, number>();
  /** By list and file: that number when the window showed its delete mark last. */
  private readonly lastDelete = new Map<string, number>();
  /** The delete marks that reads have brought since the last press. */
  private brought: { list: string; path: string; group?: number }[] = [];
  private isRead = false;
  private toastThen: number | undefined;
  /** By list and file: the kind of press that marked it for delete in the file last. */
  private readonly marker = new Map<string, Kind>();
  /** By list and file: marked by a request whose answer got lost. */
  private readonly noAnswer = new Set<string>();
  /** Those of them that were neither shown nor told since. */
  private readonly lost = new Set<string>();
  /** What the last request has marked for delete. */
  private lastMarked: readonly string[] = [];

  /** @param elsewhere by list and file: marked by another window */
  constructor(
    private readonly wrong: string[],
    private readonly elsewhere: ReadonlySet<string>
  ) {}

  /** What there is to say about these marks stays until here. */
  pressing(): void {
    this.check();
    this.brought = [];
    this.isRead = false;
    this.toastThen = useAppStore.getState().toast?.id;
  }

  travelling(isRead: boolean): void {
    this.check();
    this.isRead = isRead;
  }

  readFails(list: string): void {
    this.failedReads.set(list, (this.failedReads.get(list) ?? 0) + 1);
  }

  /** A request comes in. It may be refused. */
  isAsked(): void {
    this.lastMarked = [];
  }

  /** It was saved. These are the files it is about, and those of them marked for delete now. */
  saved(list: string, kind: Kind, files: readonly string[], marked: readonly string[]): void {
    this.lastMarked = marked;
    const keys = files.map((path) => `${list} ${path}`);
    keys.forEach((key) => [this.lost, this.noAnswer].forEach((all) => all.delete(key)));
    marked.forEach((path) => this.marker.set(`${list} ${path}`, kind));
  }

  /** Whatever it did, nobody hears of it. */
  answerLost(list: string): void {
    const keys = this.lastMarked.map((path) => `${list} ${path}`);
    keys.forEach((key) => [this.lost, this.noAnswer].forEach((all) => all.add(key)));
  }

  see(now: AppStore, before: AppStore): void {
    if (now.manifest.groups !== before.manifest.groups) this.seeDeletes(now, before);
    if (now.manifest.error !== before.manifest.error) this.seeOtherList(now);
  }

  private seeDeletes(now: AppStore, before: AppStore): void {
    const list = now.manifest.path ?? "";
    const failed = this.failedReads.get(list) ?? 0;
    const isOther = before.manifest.path !== now.manifest.path;
    const isOpened = before.manifest.loading && !now.manifest.loading;
    const inList = new Set(before.manifest.groups.flatMap((g) => g.items.map((r) => r.file_path)));
    const wasShown = new Set(deletesShown(before));
    wasShown.forEach((path) => this.lastDelete.set(`${list} ${path}`, failed));
    for (const path of deletesShown(now)) {
      const key = `${list} ${path}`;
      const isNew = !isOpened && inList.has(path) && !wasShown.has(path);
      const isLate = this.lastDelete.get(key) !== failed;
      const isBack = isOther && this.lost.has(key);
      if (!isOther || isBack) this.lost.delete(key);
      if (!this.isRead || this.elsewhere.has(key)) continue;
      // What had its answer was told by that.
      if (!(isNew && isLate && this.noAnswer.has(key)) && !isBack) continue;
      this.brought.push({ list, path, group: groupOf(now, path)?.group_number });
    }
  }

  /** What is told for good while another list is open does not come again with its own. */
  private seeOtherList({ manifest: { error, path: open } }: AppStore): void {
    if (error?.startsWith("Other list: ") !== true) return;
    for (const key of this.lost) {
      if (key.startsWith(`${open} `)) continue;
      const by = this.marker.get(key) ?? "none";
      const said = by === "action" ? "not known" : "saved after all";
      const what = by === "group" ? "Group \\d+" : TOLD_AS[by];
      if (what !== "" && new RegExp(`(${what}) ${said}`).test(error)) this.lost.delete(key);
    }
  }

  /** What reads have brought is explained as long as nobody has pressed since. */
  check(): void {
    const { manifest, toast, groupDecision } = useAppStore.getState();
    const isAboutGroup = toast !== null && toast.groupNumber !== null && toast.kind !== "undone";
    const decided = isAboutGroup ? groupDecision?.after : undefined;
    const undoable = new Set(
      [...(toast?.snapshot ?? []), ...(decided ?? [])].map((row) => row.file_path)
    );
    const isUndone = toast?.kind === "undone" && toast.id !== this.toastThen;
    // "Touched since, stays as it is": files are only counted, not named.
    const isLeft = isUndone && (toast.leftCount ?? 0) > 0;
    const shown = new Set(deletesShown());
    this.brought = this.brought.filter(({ list, path, group }) => {
      if (list !== manifest.path || !shown.has(path)) return false;
      const by = this.marker.get(`${list} ${path}`) ?? "none";
      if (undoable.has(path) || isLeft || (isUndone && by === "undo")) return true;
      if (this.isTold(path, by, group)) return true;
      this.wrong.push(`a delete mark came up on ${path}, without a message or an Undo`);
      return false;
    });
  }

  /**
   * Does a message say that this mark is there? Files are only counted, not named.
   * @param group its number when the mark came up: the Undo of a Skip can change it
   */
  private isTold(path: string, by: Kind, group?: number): boolean {
    const now = useAppStore.getState();
    const { manifest, execute } = now;
    const inGroup = groupOf(now, path);
    const question = execute.lockConflict;
    if ([...(question?.paths ?? []), ...(question?.originalPaths ?? [])].includes(path)) return true;
    const about = TOLD_AS[by];
    const inGroups = `Group (${inGroup?.group_number}|${group})`;
    const names = [inGroups, ...(about === "" ? [] : [about])];
    const told = `(${names.join("|")}) (not known|saved after all)`;
    return new RegExp(told).test(manifest.error ?? "");
  }
}
