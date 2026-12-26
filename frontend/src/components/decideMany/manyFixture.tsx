// For the tests of "Decide many at once": groups that the suggestion settles, and the real
// screen over the small server of the view's tests.

import { act, render, screen } from "@testing-library/react";
import { vi } from "vitest";

import type { FileRow, Group } from "@/api/types";
import { DecideView } from "@/components/decide/DecideView";
import { group, loadList, row, setUp, wait } from "@/components/decide/viewFixture";
import { LockConfirmDialog } from "@/components/dialogs/LockConfirmDialog";
import { NO_SESSION } from "@/lib/decideMany/session";
import { useDecideMany } from "@/store/decideMany";
import { DECIDE_MESSAGE, MANY_ACCEPT, MANY_VIEW } from "@/testids";
import { DecideManyView } from "./DecideManyView";

/** A larger photo with a date, and smaller copies without one. */
export function copies(n: number, count = 2, over: Partial<FileRow> = {}): Group {
  const rows = Array.from({ length: count }, (_, i) =>
    i === 0
      ? row(`${n}-1.jpg`, { suggestion: "keep", is_ref_winner: true, file_size_bytes: 5000 })
      : row(`${n}-${i + 1}.jpg`, {
          pixel_width: 200,
          pixel_height: 150,
          shot_date: null,
          similarity: { kind: "percent", percent: 99 },
          ...over,
        })
  );
  return { ...group(n, rows), suggestion_settles: true };
}

export const many = (count: number, from = 1): Group[] =>
  Array.from({ length: count }, (_, i) => copies(from + i));

export function resize(width: number, height: number): void {
  vi.stubGlobal("innerWidth", width);
  vi.stubGlobal("innerHeight", height);
  act(() => void window.dispatchEvent(new Event("resize")));
}

export function setUpMany(): void {
  setUp();
  resize(1440, 900);
  useDecideMany.setState({ session: NO_SESSION });
}

/** The page is on the screen, and was so for a second. */
export const look = async () => {
  await wait(20);
  await wait(1020);
};

export async function showMany(groups: Group[]): Promise<void> {
  loadList(groups);
  render(
    <>
      <DecideView />
      <DecideManyView />
      <LockConfirmDialog />
    </>
  );
  act(() => useDecideMany.getState().open());
  await look();
}

const view = () => screen.queryByTestId(MANY_VIEW);
export const openPage = () => view()?.getAttribute("data-page");
export const accepts = () => view()?.getAttribute("data-accepts") === "true";
/** The numbers of the groups on the page. */
export const onPage = () =>
  [...(view()?.querySelectorAll("section[data-group]") ?? [])].map((one) =>
    Number(one.getAttribute("data-group"))
  );
export const takenOut = () =>
  [...(view()?.querySelectorAll('section[data-out="true"]') ?? [])].map((one) =>
    Number(one.getAttribute("data-group"))
  );
export const framed = () =>
  Number(view()?.querySelector("section[data-cursor]")?.getAttribute("data-group"));
export const message = () => screen.getByTestId(DECIDE_MESSAGE).textContent;
export const button = () => screen.getByTestId(MANY_ACCEPT).textContent;
