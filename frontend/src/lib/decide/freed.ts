// How much a group can still free, so that the largest ones come first and the user can
// stop when little is left.

import type { FileRow } from "@/api/types";
import { onePerFile } from "@/lib/groupState";
import { splitClips } from "./clips";

type Rows = readonly FileRow[];

const bytes = (row: FileRow) => (Number.isFinite(row.file_size_bytes) ? row.file_size_bytes : 0);

/**
 * All files of the group but the largest picture, for one stays at least. The clip of a Live
 * Photo counts with its photo. What is marked already is no question any more, and is left
 * out; in a decided group it counts, so that the group keeps its place in the order.
 */
export function mostFreed({ items, handled }: { items: Rows; handled?: boolean }): number {
  const open = onePerFile(items).filter((row) => handled || row.user_decision !== "delete");
  const { pictures, clips } = splitClips(open);
  const sizes = pictures.map((row) =>
    clips
      .filter(({ photoPaths }) => photoPaths[0] === row.file_path)
      .reduce((sum, clip) => sum + bytes(clip.row), bytes(row))
  );
  return sizes.reduce((sum, size) => sum + size, 0) - Math.max(0, ...sizes);
}
