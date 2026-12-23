import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { patchSettings } from "@/api/client";
import {
  SCAN_BURST_GROUPING_CAMERA_RUN,
  SCAN_BURST_GROUPING_CONTENT,
  SCAN_BURST_GROUPING_ERROR,
} from "@/testids";
import { BurstGroupingField, useBurstGrouping } from "./BurstGroupingField";

vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  patchSettings: vi.fn(),
}));
const mockPatch = vi.mocked(patchSettings);

function Field({ disabled = false }: { disabled?: boolean }) {
  return <BurstGroupingField state={useBurstGrouping()} disabled={disabled} />;
}

describe("BurstGroupingField", () => {
  beforeEach(() => {
    mockPatch.mockReset();
    mockPatch.mockResolvedValue({} as never);
  });

  it("starts on the whole burst and saves the other choice at once", async () => {
    render(<Field />);
    expect(screen.getByTestId(SCAN_BURST_GROUPING_CAMERA_RUN)).toBeChecked();

    await userEvent.setup().click(screen.getByLabelText("Only photos that look alike"));

    expect(mockPatch).toHaveBeenCalledWith({ "scan.burst_grouping": "content" });
    expect(screen.getByTestId(SCAN_BURST_GROUPING_CONTENT)).toBeChecked();
    expect(screen.queryByTestId(SCAN_BURST_GROUPING_ERROR)).toBeNull();
  });

  it("goes back to the saved choice and says so when saving fails", async () => {
    mockPatch.mockRejectedValue(new Error("offline"));
    render(<Field />);

    await userEvent.setup().click(screen.getByTestId(SCAN_BURST_GROUPING_CONTENT));

    await screen.findByTestId(SCAN_BURST_GROUPING_ERROR);
    expect(screen.getByTestId(SCAN_BURST_GROUPING_CAMERA_RUN)).toBeChecked();
  });

  it("cannot be changed while a scan runs", async () => {
    render(<Field disabled />);
    await userEvent.setup().click(screen.getByTestId(SCAN_BURST_GROUPING_CONTENT));
    expect(mockPatch).not.toHaveBeenCalled();
  });
});

describe("useBurstGrouping", () => {
  beforeEach(() => {
    mockPatch.mockReset();
  });

  it("keeps a pick made before the stored value arrives", () => {
    mockPatch.mockResolvedValue({} as never);
    const { result } = renderHook(() => useBurstGrouping());
    act(() => result.current.change("content"));
    act(() => result.current.load("camera_run"));
    expect(result.current.value).toBe("content");
  });

  it("shows the stored value when it arrives after a failed save", async () => {
    mockPatch.mockRejectedValue(new Error("offline"));
    const { result } = renderHook(() => useBurstGrouping());
    await act(async () => result.current.change("camera_run"));
    act(() => result.current.load("content"));
    expect(result.current.value).toBe("content");
  });

  it("goes back to the last saved pick, not to an older loaded value", async () => {
    mockPatch.mockResolvedValueOnce({} as never).mockRejectedValue(new Error("offline"));
    const { result } = renderHook(() => useBurstGrouping());
    await act(async () => result.current.change("content"));
    act(() => result.current.load("camera_run"));
    await act(async () => result.current.change("camera_run"));
    expect(result.current.value).toBe("content");
  });

  it("a save that finishes after the dialog was reopened shows its value", async () => {
    let finish: (value: never) => void = () => {};
    mockPatch.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    const { result } = renderHook(() => useBurstGrouping());
    act(() => result.current.change("content"));
    act(() => result.current.reset());
    act(() => result.current.load("camera_run"));
    await act(async () => finish({} as never));
    expect(result.current.value).toBe("content");
  });

  it("two saves answered in reverse order leave the newer one as the saved value", async () => {
    const finish: ((value: never) => void)[] = [];
    mockPatch.mockImplementation(() => new Promise((resolve) => finish.push(resolve)));
    const { result } = renderHook(() => useBurstGrouping());
    act(() => result.current.change("content"));
    act(() => result.current.change("camera_run"));
    await act(async () => finish[1]({} as never));
    await act(async () => finish[0]({} as never));
    mockPatch.mockRejectedValue(new Error("offline"));
    await act(async () => result.current.change("content"));
    expect(result.current.value).toBe("camera_run");
  });

  it("ignores a stored value it does not know", () => {
    const { result } = renderHook(() => useBurstGrouping());
    act(() => result.current.load("by_colour"));
    expect(result.current.value).toBe("camera_run");
  });

  it("an older save that fails late does not undo a newer pick", async () => {
    let failFirst: (err: Error) => void = () => {};
    mockPatch
      .mockReturnValueOnce(new Promise((_, reject) => (failFirst = reject)))
      .mockResolvedValue({} as never);
    const { result } = renderHook(() => useBurstGrouping());
    act(() => result.current.load("content"));
    act(() => result.current.change("camera_run"));
    act(() => result.current.change("content"));
    act(() => result.current.change("camera_run"));
    await act(async () => failFirst(new Error("late")));
    await waitFor(() => expect(result.current.value).toBe("camera_run"));
    expect(result.current.saveFailed).toBe(false);
  });
});
