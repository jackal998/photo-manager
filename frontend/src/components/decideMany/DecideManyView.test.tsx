// "Decide many at once", with the real stores: a mark is set only for what was on the
// screen, looked at and not taken out, and one press takes a whole page back.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  broken,
  changeServer,
  group,
  letThrough,
  live,
  loadList,
  lockedElsewhere,
  openGroup,
  pictures,
  press,
  readAgain,
  row,
  savedMarks,
  savedRow,
  server,
  tearDown,
  wait,
} from "@/components/decide/viewFixture";
import { useDecideMany } from "@/store/decideMany";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import {
  DECIDE_KEYS_PANEL,
  DECIDE_MESSAGE_UNDO,
  LOCK_CONFIRM_BTN_UNLOCKED_ONLY,
  MAIN_MANY_NOTE,
  MAIN_MANY_OPEN,
  MANY_CLOSER,
  MANY_COUNTS,
  MANY_SUMMARY,
  MANY_SUMMARY_GO_ON,
  MANY_SUMMARY_HANDLED,
  MANY_TAKEN_OUT,
  manyPicturesTestid,
  manyToggleTestid,
} from "@/testids";
import { ManyNote } from "./ManyNote";
import {
  accepts,
  button,
  copies,
  framed,
  look,
  many,
  message,
  onPage,
  openPage,
  resize,
  setUpMany,
  showMany,
  takenOut,
} from "./manyFixture";

beforeEach(setUpMany);
afterEach(tearDown);

const click = async (testid: string) => {
  fireEvent.click(screen.getByTestId(testid));
  await wait();
};
const marksOf = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, i) => savedMarks(from + i)).join(" ");

describe("Enter accepts the page the user has seen", () => {
  it("marks its groups in one step, locks what stays, and opens the next page", async () => {
    await showMany(many(14));
    expect(onPage()).toHaveLength(12);
    expect(button()).toContain("Accept 12 groups: keep 12 files, mark 12 for delete");
    press("Enter");
    await wait();
    expect(openPage()).toBe("2");
    expect(server.pages).toHaveLength(1);
    expect(marksOf(1, 14)).toBe(`${"kd ".repeat(12)}? ?`);
    expect(savedRow("1-1.jpg").is_locked).toBe(true);
    expect(message()).toContain("12 groups accepted: 12 files kept, 12 marked for delete.");
    expect(screen.getByTestId(MANY_COUNTS)).toHaveTextContent("2 here · 2 left to look at");
  });

  it("not before the page was in view for a second", async () => {
    await showMany(many(14));
    press("Enter");
    await wait(900);
    press("Enter");
    await wait();
    expect(server.pages).toHaveLength(1);
    await wait(200);
    press("Enter");
    await wait();
    expect(marksOf(13, 14)).toBe("kd kd");
  });

  it("a held Enter accepts one page", async () => {
    await showMany(many(26));
    press("Enter");
    for (let i = 0; i < 60; i++) {
      await wait(50);
      press("Enter", { repeat: true });
    }
    expect(server.pages).toHaveLength(1);
    expect(openPage()).toBe("2");
  });

  it("not while a picture is missing, and the button says so", async () => {
    pictures.slow = (url) => url.includes("2-2.jpg");
    await showMany(many(3));
    await wait(3000);
    expect(button()).toContain("Loading pictures");
    press("Enter");
    await wait();
    expect(server.pages).toEqual([]);
  });

  it("the second does not run while another window is in front", async () => {
    const spy = { isFront: false };
    document.hasFocus = () => spy.isFront;
    try {
      await showMany(many(3));
      await wait(5000);
      expect(accepts()).toBe(false);
      spy.isFront = true;
      act(() => void window.dispatchEvent(new Event("focus")));
      await wait(500);
      expect(accepts()).toBe(false);
      await wait(600);
      expect(accepts()).toBe(true);
    } finally {
      delete (document as { hasFocus?: unknown }).hasFocus;
    }
  });

  it("a page seen once has to be seen again after it changed", async () => {
    await showMany(many(14));
    resize(1280, 720);
    await wait(100);
    expect(onPage()).toHaveLength(8);
    press("Enter");
    await wait();
    expect(server.pages).toEqual([]);
    await look();
    press("Enter");
    await wait();
    expect(server.pages[0].groups).toHaveLength(8);
  });

  it.each(["c", "?"])("not while %s has something open over the page", async (key) => {
    await showMany(many(3));
    press(key);
    await wait(2000);
    press("Enter");
    await wait();
    expect(server.pages).toEqual([]);
  });

  it("the clip of a Live Photo goes with its photo", async () => {
    const photos = [...live("a", "keep"), ...live("b", "delete")];
    await showMany([{ ...group(1, photos), suggestion_settles: true }, copies(2)]);
    expect(button()).toContain("keep 2 files + 1 clip, mark 2 + 1 clip for delete");
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kkdd");
  });
});

describe("what is taken out stays untouched", () => {
  it("by Space and by its button; it is not offered here again", async () => {
    await showMany(many(4));
    press(" ");
    press("ArrowRight");
    expect(framed()).toBe(2);
    await click(manyToggleTestid(3));
    expect(takenOut()).toEqual([1, 3]);
    expect(screen.getByTestId(MANY_TAKEN_OUT)).toHaveTextContent("2 taken out");
    press("Enter");
    await wait();
    expect(marksOf(1, 4)).toBe("? kd ? kd");
    expect(savedRow("1-1.jpg").is_locked).toBe(false);
    expect(openPage()).toBe("none");
    act(() => useDecideMany.getState().close());
    act(() => useDecideMany.getState().open());
    await wait();
    expect(onPage()).toEqual([]);
  });

  it("Space again puts it back; a held Space does it once", async () => {
    await showMany(many(2));
    press(" ");
    press(" ", { repeat: true });
    expect(takenOut()).toEqual([1]);
    press(" ");
    expect(takenOut()).toEqual([]);
  });

  it("with all taken out, Enter marks nothing and goes on; U comes back", async () => {
    await showMany(many(13));
    press("n");
    await look();
    press(" ");
    expect(button()).toContain("Accept none, next page");
    press("Enter");
    await wait();
    expect(server.pages).toEqual([]);
    expect(message()).toContain("1 taken out. Nothing was marked.");
    expect(openPage()).toBe("1");
    press("u");
    await wait();
    expect(openPage()).toBe("2");
    expect(takenOut()).toEqual([13]);
  });

  it("a group whose picture cannot be shown is out, and cannot be put back", async () => {
    pictures.broken = (url) => url.includes("2-2.jpg");
    await showMany(many(3));
    expect(takenOut()).toEqual([2]);
    expect(screen.getByTestId(manyToggleTestid(2))).toBeDisabled();
    press("ArrowRight");
    press(" ");
    press("Enter");
    await wait();
    expect(marksOf(1, 3)).toBe("kd ? kd");
  });

  it("leaving and coming back keeps the page and what was taken out", async () => {
    await showMany(many(14));
    press("n");
    await wait();
    press(" ");
    press("Escape");
    expect(openPage()).toBeUndefined();
    act(() => useDecideMany.getState().open());
    await wait(100);
    expect(openPage()).toBe("2");
    expect(takenOut()).toEqual([13]);
    expect(accepts()).toBe(false);
  });
});

describe("one press takes the page back", () => {
  it.each(["u", "z"])("%s: the file is as before, and the page opens again", async (key) => {
    await showMany(many(14));
    press("ArrowDown");
    press(" ");
    const was = takenOut();
    press("Enter");
    await wait();
    press(key, { ctrlKey: key === "z" });
    await wait();
    expect(marksOf(1, 14)).toBe(Array(14).fill("?").join(" "));
    expect(savedRow("1-1.jpg").is_locked).toBe(false);
    expect(openPage()).toBe("1");
    expect(takenOut()).toEqual(was);
    expect(framed()).toBe(was[0]);
    expect(message()).toContain("Undone. The 12 groups are open again, as they were.");
    expect(accepts()).toBe(false);
  });

  it("before the page is saved", async () => {
    await showMany(many(14));
    server.gates = [];
    press("Enter");
    await wait();
    await click(DECIDE_MESSAGE_UNDO);
    await letThrough();
    await letThrough();
    server.gates = null;
    await wait();
    expect(marksOf(1, 14)).toBe(Array(14).fill("?").join(" "));
    expect(openPage()).toBe("1");
  });

  it("a file touched since stays as it is, and the message counts it", async () => {
    await showMany(many(14));
    press("Enter");
    await wait();
    press("Escape");
    await act(async () => {
      await useAppStore.getState().setDecisions(["/p/2-2.jpg"], "ignore");
    });
    act(() => useDecideMany.getState().open());
    press("u");
    await wait();
    expect(message()).toContain("Files touched since then stay as they are: 1.");
    expect(savedRow("1-2.jpg").user_decision).toBe("");
    expect(savedRow("2-2.jpg").user_decision).toBe("ignore");
  });

  it("an Undo that is refused leaves the page decided", async () => {
    await showMany(many(14));
    press("Enter");
    await wait();
    server.refuseNext = broken();
    press("u");
    await wait();
    expect(savedMarks(1)).toBe("kd");
    expect(message()).toContain("The page could not be undone. Your decision still holds.");
    expect(openPage()).toBe("2");
    press("u");
    await wait();
    expect(marksOf(1, 14)).toBe(Array(14).fill("?").join(" "));
  });
});

describe("a page that is not saved is open again", () => {
  it("the user learns it, and the page has to be looked at again", async () => {
    await showMany(many(14));
    server.refuseNext = broken();
    press("Enter");
    await wait();
    expect(message()).toContain("The page could not be saved. Its groups still need your look.");
    expect(marksOf(1, 14)).toBe(Array(14).fill("?").join(" "));
    expect(screen.getByTestId(MANY_COUNTS)).toHaveTextContent("14 here · 14 left to look at");
    press("p");
    await look();
    expect(openPage()).toBe("1");
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kd");
  });

  it("the last page comes back in place of the summary", async () => {
    await showMany(many(2));
    server.refuseNext = broken();
    press("Enter");
    await wait();
    expect(openPage()).toBe("1");
    expect(onPage()).toEqual([1, 2]);
  });

  it("a lock set in another window stops the whole page and takes its group away", async () => {
    const groups = many(3);
    await showMany(groups);
    const elsewhere = structuredClone(groups);
    elsewhere[1].items[1].is_locked = true;
    changeServer(elsewhere);
    server.refuseNext = lockedElsewhere("2-2.jpg");
    press("Enter");
    await wait();
    await wait();
    expect(marksOf(1, 3)).toBe("? ? ?");
    expect(message()).toContain("a file in it is locked");
    expect(onPage()).toEqual([1, 3]);
  });

  it("an answer that got lost: the list is read, and it was saved after all", async () => {
    await showMany(many(14));
    server.loseNext = true;
    press("Enter");
    await wait();
    await wait();
    expect(marksOf(1, 12)).toBe(Array(12).fill("kd").join(" "));
    expect(openPage()).toBe("2");
  });
});

describe("which groups are here", () => {
  it("only those the suggestion settles, without marks, videos, or a lock in the way", async () => {
    const marked = copies(3);
    marked.items[1].user_decision = "delete";
    const locked = copies(4);
    locked.items[1].is_locked = true;
    const video = copies(5);
    video.items[1].media_type = "video";
    const unsure = { ...copies(6), suggestion_settles: false };
    const handled = { ...copies(7), handled: true };
    await showMany([copies(1), copies(2), marked, locked, video, unsure, handled, copies(8, 7)]);
    expect(onPage()).toEqual([1, 2]);
  });

  it("the odd ones first, the least alike on top, with their sign", async () => {
    const other = copies(3, 2, { pixel_height: 200 });
    const unmeasured = copies(4, 2, { similarity: { kind: "none", percent: null } as never });
    const less = copies(5, 2, { similarity: { kind: "percent", percent: 91 } });
    await showMany([copies(1), copies(2), other, unmeasured, less]);
    expect(onPage()).toEqual([5, 3, 4, 1, 2]);
    expect(screen.getByTestId(manyToggleTestid(1)).parentElement).toHaveTextContent("Less alike");
    expect(screen.getByTestId(manyToggleTestid(2)).parentElement).toHaveTextContent("Other shape");
    expect(screen.getByTestId(manyToggleTestid(3)).parentElement).not.toHaveTextContent(/alike|shape/);
  });

  it("in a burst of which two shots stay, a copy of the second one is not called less alike", async () => {
    const burst = copies(3, 4);
    // The numbers are against the Ref, which is another shot.
    const second = { suggestion: "keep", similarity: { kind: "percent", percent: 40 } } as const;
    burst.items[1] = row("3-2.jpg", second);
    burst.items[3] = { ...burst.items[3], similarity: { ...second.similarity } };
    await showMany([copies(1), burst, copies(2)]);
    expect(onPage()).toEqual([3, 1, 2]);
    expect(screen.getByTestId(manyToggleTestid(1)).parentElement).not.toHaveTextContent(/alike|shape/);
  });

  it("a group for which the user made another choice one by one is left out", async () => {
    await showMany(many(3));
    press("Escape");
    act(() => useDecideView.getState().open(2));
    await wait(500);
    press("2");
    press("Escape");
    act(() => useDecideMany.getState().open());
    await wait(100);
    expect(onPage()).toEqual([1, 3]);
  });

  it("a group that was decided elsewhere leaves the page, which then counts as new", async () => {
    const groups = many(3);
    await showMany(groups);
    const elsewhere = structuredClone(groups);
    elsewhere[0].handled = true;
    changeServer(elsewhere);
    await readAgain();
    expect(onPage()).toEqual([2, 3]);
    expect(accepts()).toBe(false);
  });
});

describe("the closer look", () => {
  it("opens at the picture that was clicked and says why it goes", async () => {
    await showMany(many(3));
    fireEvent.click(
      screen.getByTestId(manyPicturesTestid(2)).querySelector('[data-path$="2-2.jpg"]')!
    );
    await wait();
    const closer = screen.getByTestId(MANY_CLOSER);
    expect(closer).toHaveAttribute("data-group", "2");
    expect(closer).toHaveTextContent("Larger, and has a date.");
    expect(closer).toHaveTextContent("Smaller, and without a date.");
    press("n");
    expect(screen.getByTestId(MANY_CLOSER)).toHaveAttribute("data-group", "3");
    press("n");
    expect(screen.getByTestId(MANY_CLOSER)).toHaveAttribute("data-group", "3");
  });

  it("Space takes its group out, and Esc goes back one step at a time", async () => {
    await showMany(many(3));
    press("ArrowRight");
    press("c");
    await wait();
    press("c");
    await wait();
    press(" ");
    press("Escape");
    expect(screen.getByTestId(MANY_CLOSER)).toHaveTextContent("Taken out. Still needs your look.");
    press("Escape");
    expect(screen.queryByTestId(MANY_CLOSER)).toBeNull();
    expect(takenOut()).toEqual([2]);
    expect(framed()).toBe(2);
    expect(server.pages).toEqual([]);
  });
});

describe("the keys", () => {
  it("those that choose single pictures do nothing here", async () => {
    await showMany(many(3));
    for (const key of ["1", "2", "a", "d", "k"]) press(key);
    await wait();
    expect(server.pages).toEqual([]);
    expect(server.decided).toEqual([]);
    expect(takenOut()).toEqual([]);
  });

  it("in the keys panel Enter only closes it", async () => {
    await showMany(many(3));
    press("?");
    expect(screen.getByTestId(DECIDE_KEYS_PANEL)).toHaveTextContent("Decide many groups at once");
    press("Enter");
    await wait();
    expect(screen.queryByTestId(DECIDE_KEYS_PANEL)).toBeNull();
    expect(server.pages).toEqual([]);
  });

  it("the arrows go to the group above, below and beside, and stop at the edge", async () => {
    await showMany(many(12));
    press("ArrowLeft");
    expect(framed()).toBe(1);
    press("ArrowRight");
    press("ArrowDown");
    expect(framed()).toBe(6);
    press("ArrowDown");
    press("ArrowDown");
    expect(framed()).toBe(10);
    press("ArrowUp");
    expect(framed()).toBe(6);
    expect(openPage()).toBe("1");
  });
});

describe("the last page", () => {
  it("sums up and goes on with what is left", async () => {
    await showMany([...many(13), group(20)]);
    press(" ");
    press("Enter");
    await look();
    press("Enter");
    await wait();
    const summary = screen.getByTestId(MANY_SUMMARY);
    expect(summary).toHaveTextContent("Groups you accepted here12");
    expect(summary).toHaveTextContent("they still need your look1");
    expect(summary).toHaveTextContent("Delete 12 files");
    expect(summary).toHaveTextContent("2 groups still need your look.");
    await click(MANY_SUMMARY_GO_ON);
    expect(openPage()).toBeUndefined();
    expect(openGroup()).toBe("1");
  });

  it("closed after the last page, it opens again at its summary, and U takes the page back", async () => {
    await showMany(many(2));
    press("Enter");
    await wait();
    press("Escape");
    await wait();
    expect(openPage()).toBeUndefined();
    act(() => useDecideMany.getState().open());
    expect(screen.getByTestId(MANY_SUMMARY)).toHaveTextContent("Groups you accepted here2");
    press("u");
    await wait();
    expect(marksOf(1, 2)).toBe("? ?");
    expect(onPage()).toEqual([1, 2]);
  });

  it("opened again with a group that is new here, U still takes the whole last page back", async () => {
    const groups = many(3);
    groups[2].items[1].user_decision = "delete"; // so it is not offered yet
    await showMany(groups);
    expect(onPage()).toEqual([1, 2]);
    press("Enter");
    await wait();
    press("Escape");
    act(() => void useAppStore.getState().setDecisions(["/p/3-2.jpg"], ""));
    await wait();
    act(() => useDecideMany.getState().open());
    expect(onPage()).toEqual([3]);
    press("u");
    await wait();
    expect(message()).toContain("The 2 groups are open again");
    expect(onPage()).toEqual([1, 2]);
    expect(screen.getByTestId(MANY_COUNTS)).toHaveTextContent("3 here");
  });

  it("offers no more to decide when nothing is left", async () => {
    await showMany(many(2));
    press("Enter");
    await wait();
    expect(screen.queryByTestId(MANY_SUMMARY_GO_ON)).toBeNull();
    expect(screen.getByTestId(MANY_SUMMARY)).not.toHaveTextContent("still need your look.");
    await click(MANY_SUMMARY_HANDLED);
    expect(useAppStore.getState().resultView.handledOnly).toBe(true);
    act(() => useAppStore.getState().setHandledOnly(false));
  });
});

describe("the line above the list", () => {
  const showNote = (groups: Parameters<typeof loadList>[0], isOn = true) => {
    loadList(groups);
    act(() =>
      useAppStore.setState((s) => {
        s.resultView.needsLookOnly = isOn;
      })
    );
    render(<ManyNote />);
  };
  afterEach(() =>
    act(() =>
      useAppStore.setState((s) => {
        s.resultView.needsLookOnly = false;
      })
    )
  );

  it("counts the groups and opens the screen", () => {
    showNote([...many(3), group(9)]);
    expect(screen.getByTestId(MAIN_MANY_NOTE)).toHaveTextContent(
      "3 of these 4 groups have a suggestion for every file."
    );
    fireEvent.click(screen.getByTestId(MAIN_MANY_OPEN));
    expect(useDecideMany.getState().session.isOpen).toBe(true);
  });

  it.each([
    ["with one such group", [copies(1), group(9)], true],
    ["when the switch is off", many(3), false],
  ])("is not there %s", (_, groups, isOn) => {
    showNote(groups, isOn);
    expect(screen.queryByTestId(MAIN_MANY_NOTE)).toBeNull();
  });
});

it("the lock question about the Undo of a page goes back to that page", async () => {
  await showMany(many(3));
  press("Enter");
  await wait();
  // The kept photo was locked by the decision; another window locks a marked one.
  server.refuseNext = lockedElsewhere("2-2.jpg");
  press("u");
  await wait();
  await click(LOCK_CONFIRM_BTN_UNLOCKED_ONLY);
  await wait();
  expect(savedRow("1-2.jpg").user_decision).toBe("");
  expect(savedRow("2-2.jpg").user_decision).toBe("delete");
  expect(openPage()).toBe("1");
});

it("two files with one name in a group are both shown", async () => {
  const twins = copies(1);
  twins.items[1] = row("1-2.jpg", { ...twins.items[1], file_path: "/q/1-1.jpg", basename: "1-1.jpg" });
  await showMany([twins, copies(2)]);
  expect(screen.getByTestId(manyPicturesTestid(1)).querySelectorAll("[data-path]")).toHaveLength(2);
});
