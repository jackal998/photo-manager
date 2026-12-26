// "Decide one by one" while the list is read again: a group left it, so the groups
// after it have other numbers. What the view knows belongs to files, not to numbers.

import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import { DECIDE_GROUP, DECIDE_MESSAGE, LOCK_CONFIRM_BTN_UNLOCK_APPLY } from "@/testids";
import {
  broken,
  changeServer,
  group,
  leaveServer,
  letThrough,
  look,
  openGroup,
  pictures,
  press,
  readAgain,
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
/** The pictures on the screen, as "5-1 5-2". */
const shownFiles = () =>
  [...document.querySelectorAll("[data-decide-picture]")]
    .map((picture) => picture.getAttribute("data-decide-picture")!.slice(3, -4))
    .sort()
    .join(" ");
const deleted = (...names: string[]) =>
  names.map((name) => savedRow(`${name}.jpg`).user_decision === "delete");
const groups = (count: number) => Array.from({ length: count }, (_, i) => group(i + 1));

describe("a group before the open one has left the list", () => {
  it("the same pictures stay, and Enter marks those files", async () => {
    await show(groups(6), 5);
    press("1");
    press("2");
    expect(shownMarks(2)).toBe("dk");
    const asked = pictures.asked.length;
    leaveServer(2);
    await readAgain();
    expect([openGroup(), shownFiles(), shownMarks(2)]).toEqual(["4", "5-1 5-2", "dk"]);
    expect(screen.getByTestId(DECIDE_GROUP)).toHaveTextContent("Group 4");
    // Nothing was loaded again, and the user has already looked at them.
    expect(pictures.asked.slice(asked).filter((url) => url.includes("/5-"))).toEqual([]);
    press("Enter");
    await wait();
    expect(deleted("5-1", "5-2")).toEqual([true, false]);
    expect(deleted("4-1", "4-2", "6-1", "6-2")).toEqual([false, false, false, false]);
    expect(shownFiles()).toBe("6-1 6-2");
  });

  it("P and N go to the groups seen, and each keeps its unsaved choice", async () => {
    await show(groups(6), 3);
    press("1");
    press("n");
    await look();
    press("2");
    press("n");
    await look();
    expect(shownFiles()).toBe("5-1 5-2");
    leaveServer(1);
    await readAgain();
    press("p");
    await look();
    expect([openGroup(), shownFiles(), shownMarks(2)]).toEqual(["3", "4-1 4-2", "kk"]);
    press("p");
    await look();
    expect([openGroup(), shownFiles(), shownMarks(2)]).toEqual(["2", "3-1 3-2", "dd"]);
    press("n");
    press("n");
    press("n");
    await look();
    expect([openGroup(), shownFiles(), shownMarks(2)]).toEqual(["5", "6-1 6-2", "kd"]);
  });

  it("P goes past a seen group that has left", async () => {
    await show(groups(5), 1);
    press("n");
    press("n");
    await look();
    leaveServer(2);
    await readAgain();
    press("p");
    await look();
    expect(shownFiles()).toBe("1-1 1-2");
  });

  it("U brings back the group decided last, and the message names its new number", async () => {
    await show(groups(5), 3);
    press("Enter");
    await look();
    expect(message()).toContain("Group 3");
    leaveServer(1);
    // After a mark that fails the list is read again, and Undo stays possible.
    server.refuseNext = broken();
    await act(() => useAppStore.getState().setDecisions(["/p/5-1.jpg"], "delete"));
    await wait();
    expect(message()).toContain("Group 2");
    press("u");
    await look();
    expect([openGroup(), shownFiles()]).toEqual(["2", "3-1 3-2"]);
    expect([savedMarks(2), message()]).toEqual(["?", expect.stringContaining("Group 2")]);
  });

  it("a save that fails meanwhile gives its choice back to the same files", async () => {
    await show(groups(5), 3);
    press("2");
    server.gates = [];
    server.refuseNext = broken();
    press("Enter");
    leaveServer(1);
    await letThrough(); // The save fails; the list is read again after it.
    await letThrough();
    await look();
    expect(shownFiles()).toBe("4-1 4-2");
    expect(message()).toContain("Group 2");
    press("p");
    await look();
    expect([shownFiles(), shownMarks(2)]).toEqual(["3-1 3-2", "kk"]);
  });

  it("the answer to the lock question is for the files it was asked about", async () => {
    const locked = group(3, [
      row("3-1.jpg", { suggestion: "keep" }),
      row("3-2.jpg", { is_locked: true }),
    ]);
    await show([group(1), group(2), locked, group(4)], 3);
    press("Enter");
    await wait();
    leaveServer(1);
    await readAgain();
    fireEvent.click(screen.getByTestId(LOCK_CONFIRM_BTN_UNLOCK_APPLY));
    await look();
    expect(deleted("3-1", "3-2", "4-1", "4-2")).toEqual([false, true, false, false]);
    expect(shownFiles()).toBe("4-1 4-2");
  });

  it("closing goes to the group shown, by its number of now", async () => {
    await show(groups(5), 5);
    press("Escape");
    expect(useDecideView.getState().returnTo).toBe(5);
    leaveServer(2);
    await readAgain();
    expect(useDecideView.getState().returnTo).toBe(4);
    act(() => useDecideView.getState().open(null));
    press("p");
    expect(openGroup()).toBe("4");
  });
});

describe("the suggestion was for other files", () => {
  const left = () => [
    group(1, [row("1-2.jpg", { suggestion: "keep" }), row("1-3.jpg")]),
    group(2),
  ];
  /** The window took the best copy out itself, and has not read the list since. */
  const notRead = () => {
    const [first, second] = left();
    const items = first.items.map((one) => ({ ...one, suggestion: null }));
    return [{ ...first, items, isSuggestionOld: true }, second];
  };

  it("Enter marks nothing and says so, and works when the list has been read", async () => {
    await show(notRead(), 1);
    changeServer(left());
    press("Enter");
    expect(message()).toContain("its best copy is being worked out again. Nothing was marked.");
    await wait();
    expect([openGroup(), shownMarks(2), savedMarks(1)]).toEqual(["1", "kd", "?"]);
    // The pictures show another choice now: Enter waits for a look at it.
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("?");
    await look();
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kd");
  });

  it("while the list cannot be read, Enter saves what the user chose himself", async () => {
    await show(notRead(), 1);
    server.isUnreadable = true;
    changeServer(left());
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("?");
    press("1");
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("dk");
  });

  it("Undo does not bring back the choice made with a file that has gone", async () => {
    await show([group(1, 3), group(2)], 1);
    press("@", { code: "Digit2", shiftKey: true }); // keep only the second
    expect(shownMarks(3)).toBe("dkd");
    press("Enter");
    await look();
    const others = [row("1-1.jpg", { suggestion: "keep" }), row("1-3.jpg")];
    const marked = others.map((one) => ({ ...one, user_decision: "delete" as const }));
    changeServer([group(1, marked, true), group(2)]);
    await act(() => useAppStore.getState().readSuggestions());
    press("u");
    await look();
    expect([openGroup(), shownFiles(), shownMarks(2)]).toEqual(["1", "1-1 1-3", "kd"]);
  });
});

describe("the open group is not what it was", () => {
  it("it has left the list: the next one opens, and Enter waits for a look at it", async () => {
    await show(groups(5), 3);
    leaveServer(3);
    await readAgain();
    expect([openGroup(), shownFiles()]).toEqual(["3", "4-1 4-2"]);
    press("Enter");
    expect(server.decided).toEqual([]);
    await look();
    press("Enter");
    await wait();
    expect(deleted("4-1", "4-2", "5-1", "5-2")).toEqual([false, true, false, false]);
  });

  it("it was the last one: the summary opens", async () => {
    await show(groups(1));
    leaveServer(1);
    await readAgain();
    expect(openGroup()).toBe("none");
  });

  it("another window has marked it: Enter waits for a look at the new marks", async () => {
    await show(groups(3), 2);
    savedRow("2-1.jpg").user_decision = "delete";
    await readAgain();
    press("Enter");
    expect(server.decided).toEqual([]);
    await look();
    press("Enter");
    expect(server.decided).toHaveLength(1);
  });
});
