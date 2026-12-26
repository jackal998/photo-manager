import { describe, expect, it } from "vitest";

import type { FileRow, Group } from "@/api/types";
import { listIndex } from "@/lib/decide/listIndex";
import { completeDeleteGroupIds, findAllDeleteGroupIds } from "@/components/execute/ExecuteDialog";
import { deleteFolderBuckets, deleteReason } from "@/lib/deleteConfirmRows";
import { deleteTotals } from "@/lib/deleteTotals";
import { countLook } from "@/lib/needsLook";
import { markWithClips, withoutFiles } from "@/lib/patchGroups";
import { filterGroups } from "@/lib/rowFilter";

function group(groupNumber: number, ...names: string[]): Group {
  const items = names.map(
    (name) =>
      ({
        file_path: `C:\\p\\${name}`,
        folder: "C:\\p\\",
        basename: name,
        user_decision: "delete",
        is_locked: false,
        file_size_bytes: 10,
        confidence_level: "low",
        similarity: { kind: "ref" },
      }) as FileRow
  );
  // An unsure file that is alone asks something, whoever looks at it.
  return { group_number: groupNumber, member_count: items.length, items, question: "low" } as Group;
}

// The second one is what a stricter way of grouping leaves of a group: one marked file.
const groups = [group(1, "a.jpg", "b.jpg"), group(-7, "alone.jpg")];

describe("a marked file that is in no group of the list", () => {
  it("is counted and named with the files that will be deleted", () => {
    expect(deleteTotals(groups)).toEqual({ count: 3, bytes: 30, notInList: 1 });
    const named = deleteFolderBuckets(groups).flatMap((bucket) => bucket.rows);
    expect(named.map((row) => row.basename)).toEqual(["a.jpg", "b.jpg", "alone.jpg"]);
    const english = (_key: string, fallback?: string) => fallback ?? "";
    expect(deleteReason(named[2], english)).toEqual({ text: "Marked in another grouping." });
  });

  it("is asked about before Execute, without naming a group for it", () => {
    expect(completeDeleteGroupIds([groups[1]], null)).toEqual(["-7"]);
    expect(findAllDeleteGroupIds(groups, "all")).toEqual(["1"]);
  });

  it("is no group: not in the list, not in a filter, not in a count, not in the view", () => {
    expect(filterGroups(groups, "")).toEqual([groups[0]]);
    expect(filterGroups(groups, "alone")).toEqual([]);
    expect(filterGroups(groups, "", { show: "left", below: "high" })).toEqual([groups[0]]);
    expect(countLook(groups, "high").left).toBe(1);
    expect(listIndex(groups, "high")).toMatchObject({ order: [1], left: 1 });
  });

  it("stays counted when a Skip takes another file out of the list", () => {
    const left = withoutFiles(["C:\\p\\b.jpg"])(groups);
    expect(left).toEqual([groups[1]]);
    expect(withoutFiles(["C:\\p\\alone.jpg"])(groups)).toEqual([groups[0]]);
  });

  it("takes its clip along when it is a Live Photo that is kept after all", () => {
    const live = group(-8, "s2.heic", "s2.mov");
    const items = live.items.map((row) => ({
      ...row,
      live_capture: "two",
      media_type: row.basename.endsWith(".mov") ? "video" : "image",
    })) as FileRow[];
    const shown = [groups[0], { ...live, items }];
    const kept = markWithClips(shown, [items[0].file_path], new Set(), "", [], () => false);
    expect(kept.clipsIn(shown).map((row) => row.basename)).toEqual(["s2.mov"]);
    expect(deleteTotals(kept.change(shown)).count).toBe(2);
  });
});
