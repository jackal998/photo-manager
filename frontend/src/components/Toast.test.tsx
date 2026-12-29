// The undo toast (#878 slice G, open questions Q5).
//
// Q5 removed the confirm dialog from a bulk decision write and put this in its
// place, so every behaviour below is the safety net, not decoration: it says
// what happened, it says what it refused to touch, it can be reversed, and it
// goes away on its own without taking the reversal with it while the user is
// still reaching for it.

import { render, screen, act, fireEvent } from "@testing-library/react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

import { Toast, TOAST_TIMEOUT_MS } from "./Toast";
import { useAppStore } from "@/store/useAppStore";
import { useI18nStore } from "@/i18n/useI18nStore";
import type { UndoToast } from "@/store/types";
import { MAIN_TOAST, MAIN_TOAST_GROUPING_UNDO, MAIN_TOAST_UNDO } from "@/testids";

function seedToast(overrides: Partial<UndoToast> = {}) {
  act(() => {
    useAppStore.setState({
      toast: {
        id: 1,
        kind: "keep-best",
        groupNumber: 12,
        decision: null,
        affectedCount: 4,
        lockedCount: 0,
        snapshot: [],
        undoing: false,
        ...overrides,
      },
    } as never);
  });
}

describe("Toast", () => {
  let undoMock: ReturnType<typeof vi.fn>;
  let undoSkipMock: ReturnType<typeof vi.fn>;
  let undoGroupMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.useFakeTimers();
    useI18nStore.setState({ locale: "en", catalog: {} });
    undoMock = vi.fn().mockResolvedValue(undefined);
    undoSkipMock = vi.fn().mockResolvedValue(undefined);
    undoGroupMock = vi.fn().mockResolvedValue(undefined);
    act(() => {
      useAppStore.setState({
        toast: null,
        undoBulk: undoMock,
        undoGroupDecision: undoGroupMock,
        undoSkipNow: undoSkipMock,
      } as never);
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders nothing when there is no toast", () => {
    render(<Toast />);
    expect(screen.queryByTestId(MAIN_TOAST)).toBeNull();
  });

  it("names the group and the number of files it marked", () => {
    seedToast();
    render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
      "Group 12 · 4 files marked for deletion"
    );
  });

  it("uses the singular noun for a one-file write", () => {
    seedToast({ affectedCount: 1 });
    render(<Toast />);
    const toast = screen.getByTestId(MAIN_TOAST);
    expect(toast).toHaveTextContent("1 file marked for deletion");
    expect(toast.textContent).not.toContain("1 files");
  });

  it("reports locked files it left alone — Q5's promise, singular and plural", () => {
    seedToast({ lockedCount: 1 });
    const { unmount } = render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
      "1 locked file unchanged"
    );
    unmount();

    seedToast({ id: 2, lockedCount: 3 });
    render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
      "3 locked files unchanged"
    );
  });

  it("says nothing about locks when it skipped none", () => {
    seedToast({ lockedCount: 0 });
    render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST).textContent).not.toContain("locked");
  });

  it("renders the zh_TW copy", () => {
    useI18nStore.setState({
      locale: "zh_TW",
      catalog: {
        "web.toast.keep_best": "群組 {n} · 已標記 {count} 個{fileWord}待刪除",
        "web.toast.file_plural": "檔案",
        "web.toast.locked_unchanged_singular": "{count} 個鎖定的檔案未變更",
        "web.toast.undo": "復原",
      },
    });
    seedToast({ lockedCount: 1 });
    render(<Toast />);
    const toast = screen.getByTestId(MAIN_TOAST);
    expect(toast).toHaveTextContent("群組 12 · 已標記 4 個檔案待刪除");
    expect(toast).toHaveTextContent("1 個鎖定的檔案未變更");
    expect(toast).toHaveTextContent("復原");
    expect(toast.textContent).not.toContain("Undo");
  });

  it.each(["keep-best", "group-done"] as const)("Undo on a %s takes back the whole group decision", (kind) => {
    seedToast({ kind });
    render(<Toast />);
    fireEvent.click(screen.getByTestId(MAIN_TOAST_UNDO));
    expect(undoGroupMock).toHaveBeenCalledTimes(1);
    expect(undoMock).not.toHaveBeenCalled();
    expect(undoSkipMock).not.toHaveBeenCalled();
  });

  it.each([
    [{ totalCount: 5, keptCount: 5, affectedCount: 0 }, "Group 12: all 5 files kept, none marked."],
    [{ totalCount: 5, keptCount: 4, affectedCount: 1 }, "Group 12: 4 files kept, 1 marked for delete."],
    [{ totalCount: 2, keptCount: 1, affectedCount: 1 }, "Group 12: 1 file kept, 1 marked for delete."],
    // The one to notice: nothing of this group stays.
    [{ totalCount: 3, keptCount: 0, affectedCount: 3 }, "Group 12: no file kept, 3 marked for delete."],
  ])("Keep all / Done, as marked says what is left of the group: %o", (counts, text) => {
    seedToast({ kind: "group-done", lockedCount: 0, ...counts });
    render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(text);
  });

  // #909 — the immediate Skip finalizes `outcome`; a decision PATCH (what
  // undoBulk sends) cannot bring the rows back, so its Undo must route to
  // the restore action, and its sentence must say the rows LEFT, with a count.
  it("an immediate Skip also counts the clips it has freed", () => {
    seedToast({ kind: "skip-now", groupNumber: null, affectedCount: 1, freedCount: 1 });
    const { unmount } = render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent("1 clip no longer marked for delete");
    unmount();
    seedToast({ kind: "skip-now", groupNumber: null, affectedCount: 1, freedCount: 0 });
    render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).not.toHaveTextContent("clip");
  });

  it("an immediate Skip says how many files left the review, in both locales", () => {
    seedToast({ kind: "skip-now", groupNumber: null, affectedCount: 3 });
    const { unmount } = render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
      "3 files dropped from this review"
    );
    unmount();

    useI18nStore.setState({
      locale: "zh_TW",
      catalog: {
        "web.toast.skip_now": "已從本次檢閱中移除 {count} 個{fileWord}",
        "web.toast.file_plural": "檔案",
        "web.toast.undo": "復原",
      },
    });
    render(<Toast />);
    const toast = screen.getByTestId(MAIN_TOAST);
    expect(toast).toHaveTextContent("已從本次檢閱中移除 3 個檔案");
    expect(toast).toHaveTextContent("復原");
  });

  // #1009 — a Set Action apply can write the lock instead of a decision.
  it.each([
    ["bulk-lock", "2 files locked"],
    ["bulk-unlock", "2 files unlocked"],
  ] as const)("a %s says so, and its Undo is the decision PATCH", (kind, text) => {
    seedToast({ kind, groupNumber: null, affectedCount: 2, lockedCount: 0 });
    render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(text);
    fireEvent.click(screen.getByTestId(MAIN_TOAST_UNDO));
    expect(undoMock).toHaveBeenCalledTimes(1);
    expect(undoSkipMock).not.toHaveBeenCalled();
  });

  it.each([
    [{ affectedCount: 2 }, "Undone for 2 files"],
    [{ affectedCount: 1, leftCount: 1 }, "Undone for 1 file·1 file touched since stays as it is"],
    [
      { affectedCount: 0, leftCount: 2, groupNumber: 12 },
      "Undone: group 12 is open again·2 files touched since stay as they are",
    ],
    [{ affectedCount: 0 }, "There is nothing left to undo"],
  ])("after an Undo says what went back and offers no other one: %o", (counts, text) => {
    seedToast({ kind: "undone", groupNumber: null, ...counts });
    render(<Toast />);
    expect(screen.getByTestId(MAIN_TOAST).textContent).toBe(text);
    expect(screen.queryByTestId(MAIN_TOAST_UNDO)).toBeNull();
  });

  it("Undo on an immediate Skip dispatches undoSkipNow, not undoBulk", () => {
    seedToast({ kind: "skip-now", groupNumber: null, affectedCount: 1 });
    render(<Toast />);
    fireEvent.click(screen.getByTestId(MAIN_TOAST_UNDO));
    expect(undoSkipMock).toHaveBeenCalledTimes(1);
    expect(undoMock).not.toHaveBeenCalled();
  });

  it("disables Undo while one is in flight, so it cannot fire twice", () => {
    seedToast({ undoing: true });
    render(<Toast />);
    const undo = screen.getByTestId(MAIN_TOAST_UNDO);
    expect(undo).toBeDisabled();
    fireEvent.click(undo);
    expect(undoMock).not.toHaveBeenCalled();
  });

  it("dismisses itself after the timeout", () => {
    seedToast();
    render(<Toast />);
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS - 1);
    });
    expect(useAppStore.getState().toast).not.toBeNull();
    act(() => {
      vi.advanceTimersByTime(2);
    });
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("pauses its timer while hovered, and resumes with the REMAINDER", () => {
    seedToast();
    render(<Toast />);
    const toast = screen.getByTestId(MAIN_TOAST);

    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS - 1000);
    });
    fireEvent.mouseEnter(toast);
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS * 3);
    });
    // Still there: the six seconds are not running while the pointer is on it.
    expect(useAppStore.getState().toast).not.toBeNull();

    fireEvent.mouseLeave(toast);
    act(() => {
      vi.advanceTimersByTime(1100);
    });
    // Gone after the ~1s that was left — not after a fresh six.
    expect(useAppStore.getState().toast).toBeNull();
  });

  // A7: a lock refused on Undo opens the dialog over this toast. The toast must
  // not time out under the user's decision, and after Cancel it gets a full
  // budget again, so Cancel leaves it up.
  it("waits while an undo lock dialog is open, and gets a full budget after Cancel", () => {
    seedToast();
    render(<Toast />);
    act(() => {
      useAppStore.setState((s) => ({
        execute: {
          ...s.execute,
          lockConflict: { paths: ["/photos/peer.jpg"], op: "undo", originalPaths: null },
        },
      }) as never);
    });
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS * 3);
    });
    expect(useAppStore.getState().toast).not.toBeNull();

    act(() => {
      useAppStore.setState((s) => ({
        execute: { ...s.execute, lockConflict: null },
      }) as never);
    });
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS - 1);
    });
    expect(useAppStore.getState().toast).not.toBeNull();
    act(() => {
      vi.advanceTimersByTime(2);
    });
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("waits as long as nobody knows whether its action was saved, then starts again", () => {
    seedToast({ id: 1, isUnsure: true });
    render(<Toast />);
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS * 3);
    });
    seedToast({ id: 1, isUnsure: false });
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS - 1);
    });
    expect(useAppStore.getState().toast).not.toBeNull();
    act(() => {
      vi.advanceTimersByTime(2);
    });
    expect(useAppStore.getState().toast).toBeNull();
  });

  it("a NEW keep-best replaces the toast and restarts the clock", () => {
    seedToast({ id: 1, groupNumber: 12 });
    render(<Toast />);
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS - 500);
    });
    seedToast({ id: 2, groupNumber: 13, affectedCount: 2 });
    expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent("Group 13");

    // The first toast's remaining 500ms must NOT dismiss the second one.
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(useAppStore.getState().toast).not.toBeNull();
    act(() => {
      vi.advanceTimersByTime(TOAST_TIMEOUT_MS);
    });
    expect(useAppStore.getState().toast).toBeNull();
  });

  describe("the way of grouping was changed while it was up", () => {
    const change: UndoToast = {
      id: 2,
      kind: "regrouped",
      wayBefore: "look_alikes_and_bursts",
      groupNumber: null,
      decision: null,
      affectedCount: 1,
      lockedCount: 0,
      snapshot: [],
      undoing: false,
    };
    const seedChanged = (over: Partial<UndoToast> = {}) => {
      seedToast({ groupNumber: null, affectedCount: 1, keptCount: 3, totalCount: 4, ...over });
      act(() => {
        useAppStore.setState((s) => ({ manifest: { ...s.manifest, grouping: "look_alikes" } }));
      });
    };

    it("says both, and each sentence has the Undo of what it says", () => {
      const goBack = vi.fn().mockResolvedValue(undefined);
      act(() => useAppStore.setState({ changeGrouping: goBack } as never));
      seedChanged({ regrouped: { ...change } });
      render(<Toast />);
      const toast = screen.getByTestId(MAIN_TOAST);
      expect(toast).toHaveTextContent("Your last decision: 1 of 4 files marked for delete.");
      expect(toast).toHaveTextContent("Now grouping look-alikes. No mark changed");
      fireEvent.click(screen.getByTestId(MAIN_TOAST_UNDO));
      expect(undoGroupMock).toHaveBeenCalledTimes(1);
      expect(goBack).not.toHaveBeenCalled();
      fireEvent.click(screen.getByTestId(MAIN_TOAST_GROUPING_UNDO));
      expect(goBack).toHaveBeenCalledWith("look_alikes_and_bursts", true);
      expect(undoGroupMock).toHaveBeenCalledTimes(1);
    });

    it("names each Undo for those who cannot see beside which sentence it stands", () => {
      seedChanged({ regrouped: { ...change } });
      render(<Toast />);
      expect(screen.getByTestId(MAIN_TOAST_UNDO)).toHaveAccessibleName("Undo the last action");
      expect(screen.getByTestId(MAIN_TOAST_GROUPING_UNDO)).toHaveAccessibleName(
        "Undo the change of grouping"
      );
    });

    it("the only Undo of a change alone has the name of the change", () => {
      seedChanged({ ...change });
      render(<Toast />);
      expect(screen.getByTestId(MAIN_TOAST_UNDO)).toHaveAccessibleName(
        "Undo the change of grouping"
      );
    });

    it("says that an Undo worked, with the change below it", () => {
      seedChanged({
        kind: "undone",
        isReopened: true,
        affectedCount: 0,
        leftCount: 0,
        regrouped: { ...change },
      });
      render(<Toast />);
      expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
        "Undone: your last decision is taken back"
      );
      expect(screen.queryByTestId(MAIN_TOAST_UNDO)).toBeNull();
      expect(screen.getByTestId(MAIN_TOAST_GROUPING_UNDO)).toBeInTheDocument();
    });

    it("says so when every file was kept", () => {
      seedChanged({ kind: "group-done", affectedCount: 0, keptCount: 4 });
      render(<Toast />);
      expect(screen.getByTestId(MAIN_TOAST)).toHaveTextContent(
        "Your last decision: all 4 files kept."
      );
    });

    it("stays for its full time from the change on", () => {
      seedChanged();
      render(<Toast />);
      act(() => vi.advanceTimersByTime(TOAST_TIMEOUT_MS - 1000));
      seedChanged({ regrouped: { ...change } });
      act(() => vi.advanceTimersByTime(TOAST_TIMEOUT_MS - 1000));
      expect(screen.getByTestId(MAIN_TOAST_UNDO)).toBeInTheDocument();
      act(() => vi.advanceTimersByTime(1000));
      expect(screen.queryByTestId(MAIN_TOAST)).toBeNull();
    });
  });
});
