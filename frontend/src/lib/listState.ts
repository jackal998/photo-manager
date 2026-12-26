// What the list on the screen says, in one number. A write sends it, so that the
// server can tell whether this window still shows what the manifest holds: only
// then may it answer with the changed files alone. Mirrors `list_state` in
// core/app_service/review_view.py.
import type { Group } from "../api/types";
import { isListed } from "./listed";

const TABLE = Uint32Array.from({ length: 256 }, (_, byte) => {
  let value = byte;
  for (let bit = 0; bit < 8; bit++) {
    value = value & 1 ? (value >>> 1) ^ 0xedb88320 : value >>> 1;
  }
  return value;
});

export function listState(groups: readonly Group[]): number {
  const lines: string[] = [];
  for (const group of groups) {
    // It was marked and is no more: the server leaves it out then.
    if (!isListed(group) && group.items.every((row) => row.user_decision === "")) continue;
    lines.push(`${group.group_number}\t${group.handled ? 1 : 0}`);
    for (const row of group.items) {
      lines.push(`${row.file_path}\t${row.user_decision}\t${row.is_locked ? 1 : 0}`);
    }
  }
  const bytes = new TextEncoder().encode(lines.join("\n"));
  let crc = 0xffffffff;
  // By index: `for…of` takes five times as long over the 2 MB of a long list.
  for (let i = 0; i < bytes.length; i++) {
    crc = TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}
