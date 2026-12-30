import { describe, expect, it } from "vitest";

import type { FileRow } from "@/api/types";
import { live, row } from "@/components/decide/viewFixture";
import { mostFreed } from "./freed";

const sized = (path: string, size: number, over: Partial<FileRow> = {}) =>
  row(path, { file_size_bytes: size, ...over });

describe("how much a group can free at most", () => {
  it("all but the largest file, for one stays", () => {
    expect(mostFreed({ items: [sized("a.jpg", 30), sized("b.jpg", 500), sized("c.jpg", 7)] })).toBe(37);
  });

  it("a clip goes or stays with its photo", () => {
    const [still, clip] = live("a", "keep");
    still.file_size_bytes = 10;
    clip.file_size_bytes = 100;
    expect(mostFreed({ items: [still, clip, sized("b.jpg", 50)] })).toBe(50);
  });

  it("a file that is marked already is no question, until the group is decided", () => {
    const items = [sized("a.jpg", 30), sized("b.jpg", 20), sized("c.jpg", 25, { user_decision: "delete" })];
    expect(mostFreed({ items })).toBe(20);
    expect(mostFreed({ items, handled: true })).toBe(45);
  });
});
