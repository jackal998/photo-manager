// "Decide one by one": what each kind of group shows, and where the keys lead.
// The rules that protect files are in DecideView.safety.test.tsx.

import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useDecideKeysPanel } from "@/store/decideKeysPanel";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import {
  DECIDE_CLOSE_UP,
  DECIDE_CLOSE_UP_BTN,
  DECIDE_ENTER,
  DECIDE_FILES,
  DECIDE_HANDLED,
  DECIDE_KEEP_ALL,
  DECIDE_KEYS_PANEL,
  DECIDE_LEFT,
  DECIDE_MESSAGE,
  DECIDE_MESSAGE_UNDO,
  DECIDE_STAGE,
  DECIDE_STRIP,
  DECIDE_SUMMARY,
  DECIDE_SUMMARY_HANDLED,
  DECIDE_UNDO,
  decideBandTestid,
  decidePictureTestid,
  decideStripTestid,
} from "@/testids";
import {
  group,
  live,
  look,
  openGroup,
  pictures,
  press,
  row,
  savedGroup,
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

const byId = (testid: string) => screen.getByTestId(testid);
const isShown = (testid: string) => screen.queryByTestId(testid) !== null;
const enterSays = () => byId(DECIDE_ENTER).textContent;
const cursorAt = () =>
  document.querySelector(`[data-testid="${DECIDE_STAGE}"] [data-cursor]`)?.getAttribute("data-testid");
const click = async (testid: string) => {
  fireEvent.click(byId(testid));
  await wait();
};

describe("a group", () => {
  it("of two opens with the suggestion, not saved", async () => {
    await show([group(1), group(2)]);
    const second = byId(decideBandTestid(2));
    expect(second).toHaveTextContent("Will be marked for delete");
    expect(second).toHaveAttribute("data-saved", "false");
    expect(enterSays()).toContain("Keep 1 file, mark 1 for delete");
    expect(byId(DECIDE_KEEP_ALL)).toHaveTextContent("Keep all 2");
    expect(byId(DECIDE_FILES)).toHaveTextContent("2 files · 2.0 KB");
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("Nothing is marked until you press Enter.");
    expect(byId(DECIDE_LEFT)).toHaveTextContent("2 left to look at");
    expect(server.decided).toEqual([]);
  });

  it("of four shows all four large, and no strip", async () => {
    await show([group(1, 4)]);
    expect(within(byId(DECIDE_STAGE)).getAllByRole("region")).toHaveLength(4);
    expect(isShown(DECIDE_STRIP)).toBe(false);
  });

  it("of twelve shows two large and all in the strip; the button counts all", async () => {
    await show([group(1, 12)]);
    expect(within(byId(DECIDE_STAGE)).getAllByRole("region")).toHaveLength(2);
    expect(byId(DECIDE_STRIP).children).toHaveLength(12);
    expect(enterSays()).toContain("Keep 1 file, mark 11 for delete");
    // The cursor brings its picture next to the kept one.
    for (let i = 0; i < 6; i++) press("ArrowRight");
    expect(isShown(decidePictureTestid(1))).toBe(true);
    expect(cursorAt()).toBe(decidePictureTestid(8));
    // Files from 10 on have no number key: the arrows and D or K reach them.
    for (let i = 0; i < 4; i++) press("ArrowRight");
    press("k");
    expect(byId(decideStripTestid(12))).toHaveAttribute("data-mark", "keep");
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kddddddddddk");
  });

  it("of Live Photos counts the clips apart", async () => {
    await show([group(1, [...live("a", "keep"), ...live("b", "delete")])]);
    expect(byId(DECIDE_FILES)).toHaveTextContent("2 files + 2 clips");
    expect(byId(decideBandTestid(1))).toHaveTextContent("Will be kept + clip");
    expect(isShown(decidePictureTestid(3))).toBe(false);
  });

  it("of videos has players and no close-up", async () => {
    const clip = (name: string) => row(name, { media_type: "video" });
    await show([group(1, [clip("a.mp4"), clip("b.mp4")]), group(2, [clip("c.mp4"), row("d.jpg")])], 1);
    expect(byId(DECIDE_CLOSE_UP_BTN)).toBeDisabled();
    press("c");
    expect(isShown(DECIDE_CLOSE_UP)).toBe(false);
    // One picture next to a video: the close-up shows that one alone.
    press("n");
    await look();
    press("c");
    expect(within(byId(DECIDE_CLOSE_UP)).getAllByRole("region")).toHaveLength(1);
  });

  it("with a picture that the server could not read says so", async () => {
    // The server's grey square of 64 x 64 stands for "no picture".
    pictures.size = { width: 64, height: 64 };
    await show([group(1)]);
    expect(screen.getAllByText("This picture cannot be shown")).toHaveLength(2);
  });

  it("with a file on Skip keeps it, on Skip", async () => {
    await show([
      group(1, [
        row("1-1.jpg", { suggestion: "keep" }),
        row("1-2.jpg", { user_decision: "ignore" }),
        row("1-3.jpg"),
      ]),
    ]);
    expect(shownMarks(3)).toBe("kkd");
    press("Enter");
    await wait();
    expect(savedRow("1-2.jpg").user_decision).toBe("ignore");
  });
});

describe("changing the choice", () => {
  it("with the numbers, Shift, D, K and a click", async () => {
    await show([group(1, 3)]);
    press("2");
    expect(shownMarks(3)).toBe("kkd");
    press("!", { code: "Digit3", shiftKey: true });
    expect(shownMarks(3)).toBe("ddk");
    press("k");
    expect(shownMarks(3)).toBe("dkk");
    press("ArrowLeft");
    press("d", { repeat: true });
    press("ArrowRight");
    press("d");
    expect(shownMarks(3)).toBe("ddk");
    await click(decideBandTestid(1));
    expect(shownMarks(3)).toBe("kdk");
    press("9");
    expect(shownMarks(3)).toBe("kdk");
    expect(server.decided).toEqual([]);
  });

  it("is remembered when the user goes on without deciding", async () => {
    await show([group(1, 3), group(2)]);
    press("2");
    press("n");
    press("p");
    expect([openGroup(), shownMarks(3)]).toEqual(["1", "kkd"]);
  });

  it("A keeps all, whatever was chosen", async () => {
    await show([group(1, 3), group(2)]);
    press("1");
    press("a");
    await look();
    expect(savedMarks(1)).toBe("kkk");
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("Group 1: all 3 files kept, none marked.");
  });
});

describe("after a decision", () => {
  it("the bar says what was done, with a small picture per file", async () => {
    const large = group(1, 3);
    large.items.forEach((item) => (item.file_size_bytes = 9000));
    await show([large, group(2, 4), group(3)]);
    press("Enter");
    await look();
    const message = byId(DECIDE_MESSAGE);
    expect(message).toHaveTextContent("Group 1: 1 file kept, 2 marked for delete.");
    expect(message.querySelectorAll("img")).toHaveLength(3);
    // Four would not fit: only the words.
    press("Enter");
    await look();
    expect(byId(DECIDE_MESSAGE).querySelectorAll("img")).toHaveLength(0);
  });

  it.each([
    ["U", () => (press("u"), wait())],
    ["Ctrl + Z", () => (press("z", { ctrlKey: true }), wait())],
    ["the button", () => click(DECIDE_UNDO)],
    ["the button in the message", () => click(DECIDE_MESSAGE_UNDO)],
  ])("%s opens the group again as it was before Enter", async (_, undo) => {
    await show([group(1, 3), group(2)]);
    expect(byId(DECIDE_UNDO)).toBeDisabled();
    press("2");
    press("Enter");
    await look();
    await undo();
    await look();
    expect([openGroup(), shownMarks(3), savedMarks(1)]).toEqual(["1", "kkd", "?"]);
    expect(savedGroup(1).items.every((item) => !item.is_locked)).toBe(true);
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("Undone. Group 1 is open again, as it was.");
  });

  it("an Undo leaves a file alone that was marked again since, and says so", async () => {
    await show([group(1, 3), group(2)]);
    press("2");
    press("Enter");
    await look();
    const marked = savedGroup(1).items[2];
    expect(marked.user_decision).toBe("delete");
    await act(async () => {
      await useAppStore.getState().setDecisions([marked.file_path], "ignore");
    });
    press("u");
    await look();
    expect(savedGroup(1).items[2].user_decision).toBe("ignore");
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent(
      "Undone for group 1. Files touched since then stay as they are: 1."
    );
  });

  it("says what the Undo did, also when that is less than it was at the press", async () => {
    await show([group(1, 3), group(2)]);
    press("Enter");
    await look();
    const undo = { restored: 1, left: 1, isReopened: true };
    const { undoGroupDecision } = useAppStore.getState();
    useAppStore.setState({ undoGroupDecision: async () => ({ ok: true, undo }) });
    press("u");
    await look();
    useAppStore.setState({ undoGroupDecision });
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("Files touched since then stay as they are: 1.");
  });

  it("the group can be opened again: its marks are saved, Enter leaves them", async () => {
    await show([group(1), group(2), group(3)]);
    press("Enter");
    await look();
    press("p");
    await look();
    expect(byId(DECIDE_MESSAGE)).toHaveTextContent("You decided this group before.");
    expect(byId(decideBandTestid(2))).toHaveAttribute("data-saved", "true");
    expect(byId(decideBandTestid(2))).toHaveTextContent("Marked for delete");
    expect(enterSays()).toContain("Leave as it is");
    press("Enter");
    await wait();
    expect(server.decided).toHaveLength(1);
    expect(openGroup()).toBe("2");
  });

  it("Enter on it once more keeps the Undo of its decision", async () => {
    await show([group(1), group(2)]);
    press("Enter");
    await look();
    press("p");
    await look();
    press("Enter");
    await wait();
    press("u");
    await look();
    expect(savedMarks(1)).toBe("?");
  });

  it("Enter leaves it as it is, and so does the Undo of an earlier toolbar mark", async () => {
    await show([group(1), group(2)]);
    press("Enter");
    await look();
    const marked = savedGroup(1).items.find((row) => row.user_decision === "delete")!;
    await act(async () => {
      useAppStore.getState().setSelection([marked.file_path]);
      await useAppStore.getState().applyBulkDecision("");
    });
    press("Enter"); // group 2
    await look();
    press("p");
    press("p");
    await look();
    expect([openGroup(), savedMarks(1)]).toEqual(["1", "kk"]);
    press("Enter");
    await wait();
    // The list still offers it: a decision in the view has no message there.
    expect(useAppStore.getState().toast?.kind).toBe("bulk-decision");
    await act(async () => {
      await useAppStore.getState().undoBulk();
    });
    expect(savedMarks(1)).toBe("kk");
  });

  it("a saved group can be decided anew", async () => {
    await show([group(1, 3), group(2)]);
    press("Enter");
    await look();
    press("p");
    press("2");
    await look();
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kkd");
  });
});

describe("going around", () => {
  it("says when there is no other group", async () => {
    await show([group(1)]);
    press("p");
    expect(byId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "note");
    const first = byId(DECIDE_MESSAGE).textContent;
    press("n");
    expect(openGroup()).toBe("1");
    expect(byId(DECIDE_MESSAGE).textContent).not.toBe(first);
  });

  it("no group left: what was decided, and Enter does nothing more", async () => {
    await show([group(1, 3), group(2)]);
    press("Enter");
    await look();
    press("a");
    await look();
    const summary = byId(DECIDE_SUMMARY);
    expect(summary).toHaveTextContent("No group is left to look at");
    const values = within(summary)
      .getAllByRole("definition")
      .map((value) => value.textContent);
    expect(values).toEqual(["2", "3", "2 · 2.0 KB"]);
    press("Enter");
    press("a");
    expect(isShown(DECIDE_SUMMARY)).toBe(true);
    press("p");
    expect(openGroup()).toBe("2");
    press("n");
    await click(DECIDE_SUMMARY_HANDLED);
    expect(openGroup()).toBeUndefined();
    expect(useAppStore.getState().resultView.handledOnly).toBe(true);
  });

  it("Esc leaves the close-up first, then the view, and says where the list goes", async () => {
    await show([group(1), group(2)]);
    press("n");
    press("c");
    expect(isShown(DECIDE_CLOSE_UP)).toBe(true);
    press("Escape");
    expect([isShown(DECIDE_CLOSE_UP), openGroup()]).toEqual([false, "2"]);
    press("Escape");
    expect(openGroup()).toBeUndefined();
    expect(useDecideView.getState().returnTo).toBe(2);
  });

  it("the handled groups are one click away", async () => {
    await show([group(1), group(2, 2, true)]);
    expect(byId(DECIDE_HANDLED)).toHaveTextContent("1 handled");
    await click(DECIDE_HANDLED);
    expect(openGroup()).toBeUndefined();
    expect(useAppStore.getState().resultView.handledOnly).toBe(true);
  });

  it("opens at a group that is no longer there: at the first one left", async () => {
    await show([group(1, 2, true), group(2), group(3)], 99);
    expect(openGroup()).toBe("2");
  });
});

describe("the close-up", () => {
  const zoomShown = () => byId(DECIDE_CLOSE_UP).textContent?.match(/\d+%/)?.[0];

  it("shows two pictures at 100 %, zooms and decides", async () => {
    await show([group(1), group(2)]);
    press("c");
    await look();
    expect(within(byId(DECIDE_CLOSE_UP)).getAllByRole("region")).toHaveLength(2);
    expect(zoomShown()).toBe("100%");
    press("+");
    expect(zoomShown()).toBe("125%");
    press("-");
    press("-");
    expect(zoomShown()).toBe("80%");
    press("1");
    press("1");
    press("Enter");
    await look();
    expect(savedMarks(1)).toBe("kd");
    expect(isShown(DECIDE_CLOSE_UP)).toBe(false);
  });

  it("Shift + arrows move both pictures by the same way", async () => {
    pictures.size = { width: 4000, height: 3000 };
    await show([group(1)]);
    press("c");
    await look();
    const places = () =>
      [...document.querySelectorAll<HTMLElement>("[data-zoomed]")].map((e) => e.style.transform);
    const before = places();
    press("ArrowRight", { shiftKey: true });
    const after = places();
    expect(before[0]).toBe(before[1]);
    expect(after[0]).toBe(after[1]);
    expect(after[0]).not.toBe(before[0]);
  });
});

describe("the keys panel", () => {
  const settings = (seen: boolean) =>
    vi.stubGlobal(
      "fetch",
      vi.fn(async (...[, init]: Parameters<typeof fetch>) =>
        Response.json(init?.method === "PATCH" ? {} : { "ui.decide_view.keys_seen": seen })
      )
    );

  it("opens by itself the first time, and Start remembers it", async () => {
    settings(false);
    useDecideKeysPanel.setState({ state: "unknown" });
    await show([group(1)]);
    expect(isShown(DECIDE_KEYS_PANEL)).toBe(true);
    press("Enter");
    await wait();
    expect(isShown(DECIDE_KEYS_PANEL)).toBe(false);
    const patch = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(String(patch?.[1]?.body)).toContain('"ui.decide_view.keys_seen":true');
  });

  it("does not open by itself after that", async () => {
    settings(true);
    useDecideKeysPanel.setState({ state: "unknown" });
    await show([group(1)]);
    expect(isShown(DECIDE_KEYS_PANEL)).toBe(false);
  });

  it("the view works when the settings cannot be read", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.stubGlobal("fetch", vi.fn(async () => Response.error()));
    useDecideKeysPanel.setState({ state: "unknown" });
    await show([group(1)]);
    expect(isShown(DECIDE_KEYS_PANEL)).toBe(false);
    act(() => press("2"));
    expect(shownMarks(2)).toBe("kk");
  });
});

it("reads the pictures of the next two groups ahead", async () => {
  await show([group(1), group(2), group(3), group(4)]);
  const asked = (name: string) => pictures.asked.some((url) => url.includes(name));
  expect(["2-1.jpg", "3-2.jpg", "4-1.jpg"].map(asked)).toEqual([true, true, false]);
});
