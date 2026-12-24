import { describe, expect, it } from "vitest";

import type { FileRow, Group } from "../api/types";
import { listState } from "./listState";

function group(number: number, ...rows: [string, string, boolean][]): Group {
  return {
    group_number: number,
    member_count: rows.length,
    items: rows.map(
      ([path, decision, locked]) =>
        ({ file_path: path, user_decision: decision, is_locked: locked }) as FileRow
    ),
  };
}

describe("listState", () => {
  it("is the number the server computes for the same list", () => {
    // The same list and number stand in tests/test_action_answer.py. When the two
    // sides differ, every answer is the whole list again: right, but slow.
    expect(
      listState([
        group(1, ["C:\\照片\\a.jpg", "delete", true], ["C:\\b.jpg", "", false]),
        { ...group(2, ["C:\\c.jpg", "ignore", false]), handled: true },
      ])
    ).toBe(2814402409);
  });
});
