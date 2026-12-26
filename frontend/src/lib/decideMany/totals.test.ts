// The one reason under a file in the closer look: only what the list knows.

import { describe, expect, it } from "vitest";

import type { DecideRow } from "@/lib/decide/types";
import { choose, group, photo } from "@/lib/decide/testFixtures";
import type { ManyGroup } from "./candidates";
import { reasonText } from "./totals";

const large = { pixel_width: 4000, pixel_height: 3000 };
const small = { pixel_width: 400, pixel_height: 300 };
const dated = { shot_date: "2026-03-01T10:15:02" };
const undated = { shot_date: null };

function reasons(kept: Partial<DecideRow>, ...going: Partial<DecideRow>[]): string[] {
  const pictures = [photo("kept.jpg", kept), ...going.map((one, i) => photo(`${i}.jpg`, one))];
  const choice = choose({
    "kept.jpg": "keep",
    ...Object.fromEntries(going.map((_, i) => [`${i}.jpg`, "delete" as const])),
  });
  const many: ManyGroup = {
    key: "", group: group(pictures), pictures, choice, sign: null, percent: null,
  };
  return pictures.map((row) => reasonText(row, many).key.replace("web.decide.many.reason.", ""));
}

describe("reasonText", () => {
  it.each([
    ["size and date", [{ ...large, ...dated }, { ...small, ...undated }], ["kept_size_and_date", "going_size_and_date"]],
    ["size only", [{ ...large, ...dated }, { ...small, ...dated }], ["kept_size", "going_size"]],
    ["date only", [{ ...large, ...dated }, { ...large, ...undated }], ["kept_date", "going_date"]],
    [
      "the size of the file, when the pictures are the same size",
      [{ ...large, file_size_bytes: 2 }, { ...large, file_size_bytes: 1 }],
      ["kept_bytes", "going_bytes"],
    ],
    ["nothing that can be told", [large, large], ["kept", "going"]],
    ["an unknown size is not a smaller one", [{ ...large, ...dated }, { ...undated, pixel_width: null }], ["kept_date", "going_date"]],
  ] as const)("%s", (_, [kept, going], wanted) => {
    expect(reasons(kept, going)).toEqual(wanted);
  });

  it("the kept file is larger only if it is larger than all the others", () => {
    expect(reasons({ ...large, ...dated }, { ...small, ...undated }, { ...large, ...undated })).toEqual([
      "kept_date",
      "going_size_and_date",
      "going_date",
    ]);
  });
});
