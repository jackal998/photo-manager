// What must never go wrong in "Decide one by one": a mark the user did not choose.

import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { useDecideKeysPanel } from "@/store/decideKeysPanel";
import { useDecideView } from "@/store/decideView";
import {
  DECIDE_ENTER,
  DECIDE_KEYS_PANEL,
  DECIDE_MESSAGE,
  LOCK_CONFIRM_BTN_CANCEL,
  LOCK_CONFIRM_BTN_UNLOCK_APPLY,
  LOCK_CONFIRM_BTN_UNLOCKED_ONLY,
  LOCK_CONFIRM_DIALOG,
} from "@/testids";
import {
  broken,
  group,
  leaveServer,
  letThrough,
  live,
  lockedElsewhere,
  look,
  openGroup,
  pictures,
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
const click = async (testid: string) => {
  fireEvent.click(screen.getByTestId(testid));
  await wait();
};

describe("Enter decides one group, and only one the user has seen", () => {
  it("a held-down Enter decides one group", async () => {
    await show([group(1), group(2), group(3)]);
    press("Enter");
    for (let i = 0; i < 40; i++) {
      await wait(50);
      press("Enter", { repeat: true });
    }
    expect(openGroup()).toBe("2");
    expect([1, 2, 3].map(savedMarks)).toEqual(["kd", "?", "?"]);
  });

  it.each(["Enter", "a"])("%s waits until the pictures were visible for 0.3 s", async (key) => {
    await show([group(1), group(2), group(3)]);
    press(key);
    await wait(20);
    await wait(280);
    press(key);
    expect(openGroup()).toBe("2");
    await wait(20);
    press(key);
    expect(openGroup()).toBe("3");
  });

  it("the time counts from when the last large picture is there", async () => {
    pictures.slow = (url) => url.includes("2-2.jpg");
    await show([group(1), group(2)]);
    press("Enter");
    await wait(5000);
    press("Enter");
    await wait();
    expect(openGroup()).toBe("2");
    expect(savedMarks(2)).toBe("?");
  });

  it("in a large group, a picture the cursor has just brought up is waited for too", async () => {
    pictures.slow = (url) => url.includes("1-4.jpg");
    await show([group(1, 6), group(2)]);
    press("ArrowRight");
    press("ArrowRight");
    press("Enter");
    await wait(5000);
    expect(savedMarks(1)).toBe("?");
    press("ArrowLeft");
    await look();
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kddddd");
  });

  it("a picture that cannot be read does not hold up the group", async () => {
    pictures.broken = (url) => url.includes("1-2.jpg");
    await show([group(1), group(2)]);
    expect(screen.getByText("This picture cannot be shown")).toBeInTheDocument();
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kd");
  });

  it("the button waits as well, and a click on it is not repeated by Enter", async () => {
    await show([group(1), group(2), group(3)]);
    const button = screen.getByTestId(DECIDE_ENTER);
    fireEvent.mouseDown(button);
    await click(DECIDE_ENTER);
    await click(DECIDE_ENTER);
    expect(openGroup()).toBe("2");
    expect(document.activeElement).not.toBe(screen.getByTestId(DECIDE_ENTER));
  });
});

describe("keeping none", () => {
  it("needs a second Enter, and any other key takes the first one back", async () => {
    await show([group(1), group(2)]);
    press("1");
    expect(shownMarks(2)).toBe("dd");
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("?");
    expect(screen.getByTestId(DECIDE_ENTER)).toHaveTextContent(
      "Press Enter again: keep none, mark all 2"
    );
    press("ArrowRight");
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("?");
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("dd");
  });

  it("a held-down Enter is not the second one", async () => {
    await show([group(1), group(2)]);
    press("1");
    press("Enter");
    press("Enter", { repeat: true });
    await wait();
    expect(savedMarks(1)).toBe("?");
  });
});

describe("locked files", () => {
  const withLock = () => [
    group(1, [
      row("1-1.jpg", { suggestion: "keep" }),
      row("1-2.jpg", { is_locked: true }),
      row("1-3.jpg"),
    ]),
    group(2),
  ];

  it("the view asks before it changes one, and Cancel saves nothing", async () => {
    await show(withLock());
    press("Enter");
    await wait();
    expect(screen.getByTestId(LOCK_CONFIRM_DIALOG)).toBeInTheDocument();
    expect(openGroup()).toBe("1");
    await click(LOCK_CONFIRM_BTN_CANCEL);
    expect(server.decided).toEqual([]);
    expect([openGroup(), shownMarks(3)]).toEqual(["1", "kdd"]);
  });

  it("Unlocked only leaves it as it was and says so", async () => {
    await show(withLock());
    press("Enter");
    await wait();
    await click(LOCK_CONFIRM_BTN_UNLOCKED_ONLY);
    expect(savedMarks(1)).toBe("kkd");
    expect(savedRow("1-2.jpg").is_locked).toBe(true);
    expect(openGroup()).toBe("2");
    expect(message()).toContain("1 locked file not changed.");
  });

  it("Unlocked only marks nothing when the kept file is locked and marked for delete", async () => {
    const [best, ...others] = withLock()[0].items;
    const marked = { ...best, is_locked: true, user_decision: "delete" as const };
    const free = others.map((one) => ({ ...one, is_locked: false }));
    await show([group(1, [marked, ...free]), group(2)]);
    press("!", { code: "Digit1", shiftKey: true }); // keep only the first
    expect(shownMarks(3)).toBe("kdd");
    press("Enter");
    await wait();
    await click(LOCK_CONFIRM_BTN_UNLOCKED_ONLY);
    await wait();
    expect(server.decided).toEqual([]);
    expect(savedMarks(1)).toBe("?");
    expect(message()).toContain("Group 1 could not be saved: a file in it is locked.");
  });

  it("Unlock & Apply marks it", async () => {
    await show(withLock());
    press("Enter");
    await wait();
    await click(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    expect(savedMarks(1)).toBe("kdd");
    expect(openGroup()).toBe("2");
  });

  it("a lock from another window asks too, and Cancel brings the group back", async () => {
    await show([group(1), group(2)]);
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    await wait();
    expect(screen.getByTestId(LOCK_CONFIRM_DIALOG)).toBeInTheDocument();
    await click(LOCK_CONFIRM_BTN_CANCEL);
    expect(savedMarks(1)).toBe("?");
    expect(message()).toContain("Group 1");
    await look();
    press("p");
    await wait();
    expect([openGroup(), shownMarks(2)]).toEqual(["1", "kd"]);
  });
});

describe("Live Photos", () => {
  it("the clip follows its picture", async () => {
    await show([group(1, [...live("a", "keep"), ...live("b", "delete")])]);
    press("Enter");
    await wait();
    expect(savedMarks(1)).toBe("kkdd");
  });

  it("the only remaining clip of a kept picture is not marked", async () => {
    // The same capture twice, but only one copy still has its clip.
    const [picture, clip] = live("a", "delete");
    await show([
      group(1, [row("best.heic", { live_capture: "a", suggestion: "keep" }), picture, clip]),
    ]);
    press("Enter");
    await wait();
    expect(savedRow("a.heic").user_decision).toBe("delete");
    expect(savedRow("a.mov").user_decision).toBe("");
  });
});

describe("saving", () => {
  it("a failed save is shown, and the group is undecided with its choice", async () => {
    await show([group(1, 3), group(2), group(3)]);
    press("2");
    server.refuseNext = broken();
    press("Enter");
    await look();
    expect(screen.getByTestId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "failed");
    expect(message()).toContain("Group 1");
    expect([openGroup(), savedMarks(1)]).toEqual(["2", "?"]);
    press("Enter");
    await look();
    press("Enter");
    await look();
    // Not "no group is left": 1 comes round again, as the user had left it.
    expect([openGroup(), shownMarks(3)]).toEqual(["1", "kkd"]);
  });

  it("a save that fails on the summary opens its group again", async () => {
    await show([group(1)]);
    server.refuseNext = broken();
    server.gates = [];
    press("Enter");
    await wait();
    expect(openGroup()).toBe("none");
    await letThrough();
    await letThrough(); // The list is read again: it could have been saved.
    expect(openGroup()).toBe("1");
  });

  it("closing the view while a save runs loses nothing", async () => {
    await show([group(1), group(2)]);
    server.gates = [];
    press("Enter");
    await look();
    press("Enter");
    press("Escape");
    expect(openGroup()).toBeUndefined();
    await letThrough();
    await letThrough();
    expect([savedMarks(1), savedMarks(2)]).toEqual(["kd", "kd"]);
  });

  it("a failure after closing is told when the view opens again", async () => {
    await show([group(1), group(2)]);
    server.gates = [];
    server.refuseNext = broken();
    press("Enter");
    press("Escape");
    await letThrough();
    await letThrough(); // The list is read again.
    expect(savedMarks(1)).toBe("?");
    act(() => useDecideView.getState().open(1));
    await look();
    expect([openGroup(), shownMarks(2)]).toEqual(["1", "kd"]);
    expect(message()).toContain("Group 1 could not be saved. It still needs your look.");
    // Told once: it is no news the next time.
    press("Escape");
    act(() => useDecideView.getState().open(1));
    expect(message()).toContain("Nothing is marked until you press Enter.");
  });

  it("it is told first, also when the view opens at a group decided before", async () => {
    await show([group(1), group(2, 2, true)]);
    server.gates = [];
    server.refuseNext = broken();
    press("Enter");
    press("Escape");
    await letThrough();
    await letThrough(); // The list is read again.
    act(() => useDecideView.getState().open(2));
    expect(message()).toContain("Group 1 could not be saved.");
  });

  it("a save without an answer is told when its group has left the list as well", async () => {
    await show([group(1), group(2)]);
    server.gates = [];
    server.refuseNext = broken();
    press("Enter");
    leaveServer(1);
    await letThrough();
    await letThrough(); // The list is read again.
    expect(screen.getByTestId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "failed");
    expect(message()).toContain(
      "It is not known whether a group was saved. It is no longer in the list."
    );
  });
});

describe("Undo with a lock from another window", () => {
  const undoAgainstALock = async () => {
    await show([group(1), group(2)]);
    press("1");
    press("2");
    press("Enter");
    await look();
    expect(savedMarks(1)).toBe("dk");
    server.refuseNext = lockedElsewhere("1-1.jpg");
    press("u");
    await wait();
    expect(screen.getByTestId(LOCK_CONFIRM_DIALOG)).toBeInTheDocument();
  };

  it("Unlock & Apply undoes it: the message says so and the choice is back", async () => {
    await undoAgainstALock();
    await click(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    await look();
    expect([openGroup(), savedMarks(1), shownMarks(2)]).toEqual(["1", "?", "dk"]);
    expect(screen.getByTestId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "undone");
  });

  it("Cancel: the decision holds, and the message says so", async () => {
    await undoAgainstALock();
    await click(LOCK_CONFIRM_BTN_CANCEL);
    expect(savedMarks(1)).toBe("dk");
    expect(message()).toContain(
      "Group 1 could not be undone: a file in it is locked. Your decision still holds."
    );
  });

  it("Unlocked only: the locked file keeps its mark, and the choice is back too", async () => {
    await undoAgainstALock();
    await click(LOCK_CONFIRM_BTN_UNLOCKED_ONLY);
    await look();
    expect(savedRow("1-1.jpg").user_decision).toBe("delete");
    expect([savedMarks(1), shownMarks(2)]).toEqual(["?", "dk"]);
    expect(screen.getByTestId(DECIDE_MESSAGE)).toHaveAttribute("data-kind", "undone");
  });
});

describe("two saves that both meet a lock", () => {
  /** Both groups were saved at once; the server refuses one after the other. */
  const refuseBoth = async () => {
    await show([group(1), group(2), group(3)]);
    server.gates = [];
    server.refuseNext = lockedElsewhere("1-2.jpg");
    press("Enter");
    await look();
    press("2");
    press("1"); // Group 2: delete the first, keep the second.
    press("Enter");
    server.refuseNext = lockedElsewhere("2-1.jpg");
    await letThrough();
    await letThrough();
    server.gates = null;
  };
  const question = () => screen.getByTestId(LOCK_CONFIRM_DIALOG).textContent;

  it("the first is told, the question is about the last, and nothing follows it", async () => {
    await refuseBoth();
    expect(message()).toContain(
      "Group 1 could not be saved: a file in it is locked. It still needs your look."
    );
    expect(question()).toContain("/p/2-1.jpg");
    await click(LOCK_CONFIRM_BTN_UNLOCK_APPLY);
    await wait(400);
    expect(screen.queryByTestId(LOCK_CONFIRM_DIALOG)).toBeNull();
    expect([savedMarks(1), savedMarks(2)]).toEqual(["?", "dk"]);
  });

  it("after Cancel both are told and undecided, each with its choice", async () => {
    await refuseBoth();
    await click(LOCK_CONFIRM_BTN_CANCEL);
    expect(message()).toContain("Group 1 could not be saved");
    expect(message()).toContain("Group 2 could not be saved");
    expect([savedMarks(1), savedMarks(2), savedMarks(3)]).toEqual(["?", "?", "?"]);
    press("p");
    expect([openGroup(), shownMarks(2)]).toEqual(["2", "dk"]);
    press("p");
    expect([openGroup(), shownMarks(2)]).toEqual(["1", "kd"]);
  });
});

describe("the keys", () => {
  it("are off while a question or a menu lies on top", async () => {
    await show([group(1), group(2)]);
    const layer = document.createElement("div");
    document.body.append(layer);
    for (const role of ["menu", "dialog", "alertdialog"]) {
      layer.setAttribute("role", role);
      for (const key of ["Enter", "a", "n", "2", "Escape"]) press(key);
    }
    await wait();
    expect([openGroup(), shownMarks(2), server.decided]).toEqual(["1", "kd", []]);
    layer.remove();
    press("Enter");
    expect(openGroup()).toBe("2");
  });

  describe("with videos", () => {
    const player = () => document.querySelector("video")!;
    const start = async () => {
      const best = row("1-1.mp4", { media_type: "video", suggestion: "keep" });
      await show([group(1, [best, row("1-2.mp4", { media_type: "video" })]), group(2)]);
      fireEvent.click(screen.getAllByLabelText("Play video")[0]);
      player().tabIndex = 0; // jsdom does not know that a player takes the focus.
    };

    it("Enter and Space on a player reached with Tab are the player's", async () => {
      await start();
      press("Tab");
      act(() => player().focus());
      await wait(400);
      expect(document.activeElement).toBe(player());
      for (const key of ["Enter", " "]) {
        // True: nobody took the key, so the browser gives it to mute or pause.
        expect(fireEvent.keyDown(player(), { key })).toBe(true);
      }
      await wait();
      expect([openGroup(), server.decided]).toEqual(["1", []]);
    });

    it("on a player that was only clicked, Enter still saves the choice", async () => {
      await start();
      press("Tab");
      await wait(400);
      // The buttons of a player send no mouse event, they only take the focus.
      act(() => player().focus());
      expect(fireEvent.keyDown(document.activeElement!, { key: "Enter" })).toBe(false);
      await wait();
      expect(savedMarks(1)).toBe("kd");
    });

    it("no key does anything while a player fills the screen", async () => {
      await start();
      const marks = shownMarks(2);
      // jsdom has no full screen.
      Object.defineProperty(document, "fullscreenElement", { value: player(), configurable: true });
      for (const key of ["Enter", "a", "1", "n", "u", "Escape", "?", " "]) {
        expect(fireEvent.keyDown(player(), { key, code: key === "1" ? "Digit1" : "" })).toBe(true);
      }
      Reflect.deleteProperty(document, "fullscreenElement");
      await wait();
      expect([openGroup(), shownMarks(2), server.decided]).toEqual(["1", marks, []]);
      expect(screen.queryByTestId(DECIDE_KEYS_PANEL)).toBeNull();
    });
  });

  it("only close the keys panel while that is open, and a held Enter does not", async () => {
    await show([group(1), group(2)]);
    press("?");
    expect(screen.getByTestId(DECIDE_KEYS_PANEL)).toBeInTheDocument();
    for (const key of ["a", "n", "2"]) press(key);
    press("Enter", { repeat: true });
    expect(screen.getByTestId(DECIDE_KEYS_PANEL)).toBeInTheDocument();
    press("Enter");
    expect(screen.queryByTestId(DECIDE_KEYS_PANEL)).toBeNull();
    expect([openGroup(), shownMarks(2), server.decided]).toEqual(["1", "kd", []]);
  });

  it("decide nothing before it is known whether the panel opens by itself", async () => {
    await show([group(1), group(2)]);
    act(() => useDecideKeysPanel.setState({ state: "asking" }));
    press("Enter");
    expect(openGroup()).toBe("1");
  });
});
