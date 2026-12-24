// "Decide one by one" while another list, or the same one, is being opened: Enter
// is only for the files whose pictures the user has seen, in the list they were in.

import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { StatusBar } from "@/components/StatusBar";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import { LOCK_CONFIRM_DIALOG, MAIN_STATUS_DECIDE } from "@/testids";
import {
  OTHER_LIST,
  changeServer,
  group,
  letThrough,
  loadList,
  look,
  openGroup,
  press,
  readAgain,
  row,
  savedMarks,
  server,
  setUp,
  show,
  shownMarks,
  tearDown,
  wait,
} from "./viewFixture";

beforeEach(setUp);
afterEach(tearDown);

const groups = (count: number) => Array.from({ length: count }, (_, i) => group(i + 1));
/** The numbers are the same as in the first list, the files are not. */
const otherGroups = (count: number) =>
  Array.from({ length: count }, (_, i) =>
    group(i + 1, [row(`other-${i + 1}a.jpg`, { suggestion: "keep" }), row(`other-${i + 1}b.jpg`)])
  );
const open = (n: number | null) => act(() => useDecideView.getState().open(n));

/** Press a key at the moment the store has the new list and nothing is drawn yet. */
function pressBeforeDrawing(key: string): () => void {
  return useAppStore.subscribe((now, before) => {
    if (now.manifest.groups !== before.manifest.groups) press(key);
  });
}

describe("another list", () => {
  it("while it is loading the view does not open, by key or by button", async () => {
    loadList(groups(3));
    render(<StatusBar statusText="" />);
    expect(screen.getByTestId(MAIN_STATUS_DECIDE)).toBeEnabled();
    server.other = otherGroups(3);
    server.gates = [];
    await readAgain(OTHER_LIST);
    expect(screen.getByTestId(MAIN_STATUS_DECIDE)).toBeDisabled();
    open(2);
    expect(useDecideView.getState().session.isOpen).toBe(false);
    await letThrough();
    expect(useDecideView.getState().session.isOpen).toBe(false);
    expect(screen.getByTestId(MAIN_STATUS_DECIDE)).toBeEnabled();
  });

  it("Enter in the moment it arrives marks nothing", async () => {
    await show(groups(5), 2);
    server.other = otherGroups(5);
    const stop = pressBeforeDrawing("Enter");
    await readAgain(OTHER_LIST);
    stop();
    expect(server.decided).toEqual([]);
    expect([1, 2, 3].map(savedMarks)).toEqual(["?", "?", "?"]);
  });

  it("closes the view, and nothing of the last list is known any more", async () => {
    await show(groups(5), 2);
    press("2");
    press("n");
    await look();
    server.other = otherGroups(5);
    await readAgain(OTHER_LIST);
    expect(openGroup()).toBeUndefined();
    await look();
    press("Enter");
    await wait();
    expect(server.decided).toEqual([]);
    open(2);
    await look();
    expect([openGroup(), shownMarks(2)]).toEqual(["2", "kd"]);
    press("p");
    expect(openGroup()).toBe("2");
    press("Enter");
    await wait();
    expect(savedMarks(2)).toBe("kd");
  });

  it("with the same files: an unsaved choice of the last list does not count", async () => {
    await show(groups(2), 1);
    press("2");
    expect(shownMarks(2)).toBe("kk");
    press("Escape");
    server.other = groups(2);
    await readAgain(OTHER_LIST);
    open(1);
    await look();
    expect([openGroup(), shownMarks(2)]).toEqual(["1", "kd"]);
  });

  it("takes the lock question with it", async () => {
    await show([group(1, [row("1-1.jpg", { suggestion: "keep" }), row("1-2.jpg", { is_locked: true })])]);
    press("Enter");
    await wait();
    expect(screen.getByTestId(LOCK_CONFIRM_DIALOG)).toBeInTheDocument();
    server.other = otherGroups(2);
    await readAgain(OTHER_LIST);
    act(() => useDecideView.getState().answerLocks("unlock", ["/p/1-2.jpg"]));
    await wait();
    expect(server.decided).toEqual([]);
  });
});

describe("the same list again", () => {
  it("with other files under the number: Enter waits for a look at them", async () => {
    await show(groups(3), 2);
    changeServer([group(1), group(2, [row("new-a.jpg"), row("new-b.jpg")]), group(3)]);
    const stop = pressBeforeDrawing("Enter");
    await readAgain();
    stop();
    press("Enter");
    expect(server.decided).toEqual([]);
  });
});

it("Enter is for the pictures seen, whatever puts another group on the screen", async () => {
  await show(groups(3), 1);
  // No step of the view: the clock was not told that anything changed.
  const swap = () =>
    useDecideView.setState((s) => ({ session: { ...s.session, group: 2 } }));
  act(() => {
    swap();
    press("Enter");
  });
  expect(server.decided).toEqual([]);
  await wait(20);
  press("Enter");
  await wait(200);
  press("Enter");
  expect(server.decided).toEqual([]);
  await wait(200);
  press("Enter");
  await wait();
  expect(server.decided.map((sent) => sent.file_paths)).toEqual([["/p/2-1.jpg", "/p/2-2.jpg"]]);
});
