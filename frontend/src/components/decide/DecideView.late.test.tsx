// "Decide one by one" goes on before a save has its answer. An answer that comes
// late may only ask while nothing was pressed since; what was not saved is told.

import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import {
  DECIDE_MESSAGE,
  DECIDE_MESSAGE_UNDO,
  LOCK_CONFIRM_BTN_CANCEL,
  LOCK_CONFIRM_BTN_UNLOCK_APPLY,
  LOCK_CONFIRM_DIALOG,
} from "@/testids";
import {
  broken,
  group,
  letThrough,
  lockedElsewhere,
  look,
  openGroup,
  press,
  row,
  savedMarks,
  savedRow,
  server,
  setUp,
  show,
  shownMarks,
  tearDown,
  wait,
} from "./viewFixture";

beforeEach(setUp);
afterEach(tearDown);

const message = () => screen.getByTestId(DECIDE_MESSAGE).textContent;
const question = () => screen.queryByTestId(LOCK_CONFIRM_DIALOG)?.textContent ?? null;
const open = (n: number) => act(() => useDecideView.getState().open(n));
const click = async (testid: string) => {
  fireEvent.click(screen.getByTestId(testid));
  await wait();
};
/** A decision made in the list, or anywhere else but in the view. */
const keepAllInList = async (n: number) => {
  const keepAll = { groupNumber: n, deletePaths: [], lockPaths: [], source: "keep-all" as const };
  await act(async () => void useAppStore.getState().decideGroup(keepAll));
};
/** Every request on its way, and those that follow, have their answer. */
const letAllThrough = async () => {
  while (server.gates?.length) await letThrough();
  server.gates = null;
  await wait();
};

describe("a lock in the way of a decision that has a newer one", () => {
  it("is not asked about, and the newer decision is saved", async () => {
    await show([group(1), group(2)]);
    savedRow("1-2.jpg").is_locked = true;
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    await look();
    press("p");
    await look();
    press("a");
    await letThrough();
    expect(question()).toBeNull();
    await letThrough();
    await wait(400);
    expect([question(), savedMarks(1)]).toEqual([null, "kk"]);
    expect(savedRow("1-2.jpg").is_locked).toBe(true);
    expect(screen.getByTestId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "decided");
  });

  it("both refused: only the newer one is asked about and sent again", async () => {
    await show([group(1, 3), group(2)]);
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter"); // Keep the first alone.
    await look();
    press("p");
    await look();
    press("3");
    press("Enter"); // Keep the first and the third.
    server.refuseNext = lockedElsewhere("1-2.jpg");
    await letThrough();
    expect(question()).toBeNull();
    await letThrough();
    expect(question()).toContain("/p/1-2.jpg");
    server.gates = null;
    await click(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    await wait(400);
    expect([question(), savedMarks(1)]).toEqual([null, "kdk"]);
    expect(server.decided).toHaveLength(1);
  });

  it("is not asked about after Undo, which brings the choice back", async () => {
    await show([group(1), group(2)]);
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    press("u");
    await letThrough();
    await letThrough();
    expect([question(), savedMarks(1), openGroup()]).toEqual([null, "?", "1"]);
    expect(shownMarks(2)).toBe("kd");
    expect(message()).toContain("Group 1 could not be saved: a file in it is locked.");
  });

  it.each([1, 2])("goes from the screen when group %s is decided in the list", async (n) => {
    await show([group(1), group(2), group(3)]);
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    await look();
    expect(question()).toContain("/p/1-2.jpg");
    await keepAllInList(n);
    await wait(400);
    expect(question()).toBeNull();
    expect(useAppStore.getState().manifest.error).toContain("Group 1 not saved");
    expect([savedMarks(1), savedMarks(2)]).toEqual(n === 1 ? ["kk", "?"] : ["?", "kk"]);
    if (n === 1) expect(message()).not.toContain("could not be saved");
    else expect(message()).toContain("Group 1 could not be saved: a file in it is locked.");
  });

  it("goes from the screen for a press in the list, and the choice comes back", async () => {
    await show([group(1, 3), group(2), group(3)]);
    press("3");
    expect(shownMarks(3)).toBe("kdk");
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    await look();
    await keepAllInList(2);
    open(1);
    await look();
    expect(shownMarks(3)).toBe("kdk");
  });

  it("asks about the lock before it sends when the same key is pressed again", async () => {
    await show([group(1), group(2), group(3)]);
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    await look();
    press("Enter");
    await letAllThrough();
    expect([question(), savedMarks(1), savedMarks(2)]).toEqual([null, "?", "kd"]);
    press("p");
    press("p");
    await look();
    expect([openGroup(), shownMarks(2)]).toEqual(["1", "kd"]);
    const sent = server.decided.length;
    press("Enter");
    expect(question()).toContain("/p/1-2.jpg");
    expect(server.decided).toHaveLength(sent);
  });

  it("is told, not asked, while the user is asked about a newer choice", async () => {
    const files = [row("1-1.jpg", { suggestion: "keep" }), row("1-2.jpg"), row("1-3.jpg", { is_locked: true })];
    await show([group(1, files), group(2)]);
    press("3");
    if (shownMarks(3) !== "kdk") press("3");
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    await look();
    press("p");
    await look();
    press("3");
    press("Enter"); // Would mark the locked third file: asked before it is sent.
    expect(question()).toContain("/p/1-3.jpg");
    await letThrough();
    expect(question()).toContain("/p/1-3.jpg");
    await click(LOCK_CONFIRM_BTN_CANCEL);
    await wait(400);
    expect([question(), savedMarks(1)]).toEqual([null, "?"]);
    expect(message()).toContain("Group 1 could not be saved: a file in it is locked.");
  });
});

it("two saves of one group that both fail: it opens with the last choice", async () => {
  await show([group(1, 3), group(2)]);
  server.gates = [];
  server.refuseNext = broken();
  press("Enter"); // Keep the first alone.
  await look();
  press("p");
  await look();
  press("3");
  expect(shownMarks(3)).toBe("kdk");
  press("Enter"); // Keep the third too.
  server.refuseNext = broken();
  await letAllThrough();
  expect([question(), savedMarks(1)]).toEqual([null, "?"]);
  open(1);
  await look();
  expect(shownMarks(3)).toBe("kdk");
});

describe("a late Undo", () => {
  it("that is refused after another decision asks nothing and undoes nothing else", async () => {
    await show([group(1), group(2), group(3)]);
    press("Enter");
    await look();
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("u");
    press("n");
    await look();
    press("Enter");
    await letAllThrough();
    await wait(400);
    expect(question()).toBeNull();
    expect([savedMarks(1), savedMarks(2)]).toEqual(["kd", "kd"]);
    expect(message()).toContain("Group 1 could not be undone: a file in it is locked.");
  });

  it("that is refused after a newer decision for its own group says nothing", async () => {
    await show([group(1), group(2)]);
    press("Enter");
    await look();
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("u");
    await look();
    press("a");
    await letAllThrough();
    expect([question(), savedMarks(1)]).toEqual([null, "kk"]);
    expect(screen.getByTestId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "decided");
  });
});

describe('"could not be saved, it still needs your look"', () => {
  it("is not said of a decision that a newer one has replaced", async () => {
    await show([group(1), group(2), group(3)]);
    server.gates = [];
    server.refuseNext = broken();
    press("Enter");
    await look();
    press("p");
    await look();
    press("a");
    await letAllThrough();
    expect(savedMarks(1)).toBe("kk");
    expect(screen.getByTestId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "decided");
    expect(useAppStore.getState().manifest.error).toBeNull();
  });

  it.each(["before", "after"])(
    "is not said when the list decided the group %s the answer",
    async (when) => {
      await show([group(1), group(2)]);
      server.gates = [];
      server.refuseNext = broken();
      press("Enter");
      press("Escape");
      if (when === "before") await keepAllInList(1);
      await letAllThrough();
      if (when === "after") await keepAllInList(1);
      await wait();
      expect(savedMarks(1)).toBe("kk");
      open(2);
      expect(message()).not.toContain("could not be saved");
    }
  );

  it("of a group decided before: the old decision holds, and the choice is kept", async () => {
    await show([group(1), group(2, 2, true)], 2);
    expect(shownMarks(2)).toBe("kk");
    press("2");
    server.refuseNext = broken();
    press("Enter");
    await wait();
    expect(message()).toContain("Group 2 could not be saved. The decision from before still holds.");
    open(2);
    await look();
    expect([savedMarks(2), shownMarks(2)]).toEqual(["kk", "kd"]);
  });
});

describe("an answer that comes when the user is in the list again", () => {
  /** Enter on group 1, back to the list, and the server knows a lock on its second file. */
  async function leaveBeforeTheAnswer(second = group(2)) {
    await show([group(1, 3), second]);
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    press("Escape");
  }

  it("asks nothing about files marked since, and their marks are what the view shows", async () => {
    await leaveBeforeTheAnswer();
    await act(async () => {
      void useAppStore.getState().setDecisions(["/p/1-3.jpg"], "delete");
    });
    await letAllThrough();
    expect(question()).toBeNull();
    open(1);
    await look();
    expect(message()).toContain("Group 1 could not be saved");
    expect(shownMarks(3)).toBe("kkd");
  });

  it("is told, and leaves the question that the list has open alone", async () => {
    await leaveBeforeTheAnswer(group(2, [row("2-1.jpg"), row("2-2.jpg", { is_locked: true })]));
    await act(async () => void useAppStore.getState().keepBest(2, { askAboutLocks: true }));
    const about2 = question();
    await letAllThrough();
    expect(question()).toBe(about2);
    expect(useAppStore.getState().manifest.error).toContain("Group 1 not saved, still left");
    await click(LOCK_CONFIRM_BTN_CANCEL);
    await wait(400);
    expect([question(), savedMarks(1), savedMarks(2)]).toEqual([null, "?", "?"]);
  });
});

describe("an answer that got lost while the list cannot be read either", () => {
  const NOT_KNOWN = "It is not known whether group 1 was saved.";
  const canUndo = () => screen.queryByTestId(DECIDE_MESSAGE_UNDO) !== null;
  /** Any press that is saved: the list is read again after it. */
  const pressInList = async () => {
    server.isUnreadable = false;
    await act(async () => void useAppStore.getState().setLocks(["/p/2-1.jpg"], true));
    await wait();
  };
  async function decideAndLose() {
    await show([group(1), group(2)]);
    server.isUnreadable = true;
    server.loseNext = true;
    press("Enter");
    await look();
  }

  it("is told as not known, with its Undo, and as decided when the list has it", async () => {
    await decideAndLose();
    expect([message(), canUndo()]).toEqual([expect.stringContaining(NOT_KNOWN), true]);
    await pressInList();
    expect(message()).toContain("Group 1: 1 file kept, 1 marked for delete.");
    expect([canUndo(), savedMarks(1)]).toEqual([true, "kd"]);
  });

  it("is told as not saved, and the choice comes back, when the list does not have it", async () => {
    await show([group(1), group(2)]);
    press("2");
    server.isUnreadable = true;
    server.refuseNext = broken();
    press("Enter");
    await look();
    expect(message()).toContain(NOT_KNOWN);
    await pressInList();
    expect(message()).toContain("Group 1 could not be saved. It still needs your look.");
    press("p");
    await look();
    expect([openGroup(), shownMarks(2)]).toEqual(["1", "kk"]);
  });

  it("Undo claims nothing before the list was read, and then it is done", async () => {
    await decideAndLose();
    press("u");
    await look();
    expect(message()).toContain("It is not known whether the Undo of group 1 was saved.");
    expect([canUndo(), savedMarks(1)]).toEqual([true, "kd"]);
    server.isUnreadable = false;
    press("u");
    await look();
    expect(message()).toContain("Undone. Group 1 is open again, as it was.");
    expect([savedMarks(1), openGroup()]).toEqual(["?", "1"]);
  });

  it("is told as saved after all when a newer decision has taken its Undo", async () => {
    await decideAndLose();
    server.isUnreadable = false;
    press("Enter");
    await wait(400);
    expect([savedMarks(1), savedMarks(2)]).toEqual(["kd", "kd"]);
    expect(message()).toContain("Group 1 was saved after all.");
  });
});

it("in a large group a picture brought up by the cursor starts no new 0.3 s", async () => {
  await show([group(1, 6), group(2)]);
  press("ArrowRight");
  await wait(20); // It is drawn; see the safety test for one that is not.
  press("Enter");
  await wait();
  expect(savedMarks(1)).toBe("kddddd");
});
