// The Execute confirm's auditable body (#917, design REPLY Q6).
//
// REPLY §Q6: «A number ("delete 23 files") can only be accepted or cancelled
// wholesale. A list with reasons can be *checked*, which is what turns the
// moment from a leap into a review.» Two things carry that:
//
//   - **folder buckets** with a per-folder count and size subtotal — «this is
//     how users notice "wait, why is anything from /fake/photos/keepers in
//     here"»;
//   - **one reason line per file**, reusing the Similarity badge vocabulary
//     verbatim so the sentence under a row says the same thing its badge does.
//
// Pure data + a pure string builder: the dialog renders, this module decides.
// Keeping the reason text here (rather than inline in the JSX) is what lets a
// unit test walk every `SimilarityKind` without mounting a modal.

import type { Group, Similarity } from "@/api/types";
import { isListed } from "@/lib/listed";
import type { TranslateFn } from "@/lib/reason";
import { similarityBadgeState } from "@/lib/similarityBadge";

/** One delete-marked row as the confirm dialog needs it. */
export interface DeleteConfirmRow {
  path: string;
  basename: string;
  bytes: number;
  similarity: Similarity;
  /** "EXACT" is the same picture (#1047: a REVIEW row at distance 0 is not);
   *  only `same_file_as_ref` says the same file. */
  action: string;
  same_file_as_ref?: boolean;
  /** False when this confirmation deletes the Ref too: then no copy of the
   *  file is promised to remain. */
  refStays: boolean;
  /**
   * Basename of this row's group keeper (`similarity.kind === "ref"`), which
   * the "Identical to X" / "another version of X" phrasings name.
   * `null` when the group has no Ref row — the reason line then falls back to
   * a keeper-free phrasing rather than printing "of null".
   */
  refBasename: string | null;
  /** False for a file that is in no group of the list (lib/listed.ts). */
  isInList?: boolean;
}

/** Delete rows sharing one folder, with the subtotal Q6 asks for. */
export interface DeleteFolderBucket {
  folder: string;
  count: number;
  bytes: number;
  rows: DeleteConfirmRow[];
}

/** A row whose size never made it into the manifest contributes 0, not NaN —
 *  the same rule `deleteTotals` applies, so the subtotals add up to the total. */
function safeBytes(n: number): number {
  return Number.isFinite(n) ? n : 0;
}

/**
 * Bucket the delete-marked rows Execute is about to act on, by folder.
 *
 * `scopePaths` is the SAME scope the execute call will send: `null` means the
 * unscoped commit (every delete row in `groups`), and a list narrows to those
 * paths — "Execute (only selected)" sends `sel.selectedPaths`, a non-"all"
 * type filter sends the visible decided rows. Listing rows outside that scope
 * would name files the run will NOT delete and make the pinned total disagree
 * with what the server does, which is the one number this dialog exists to be
 * trusted on.
 *
 * Folders come back in ascending path order (deterministic across renders and
 * across a manifest reload that reorders groups); rows keep their manifest
 * order inside each bucket.
 */
export function deleteFolderBuckets(
  groups: readonly Group[],
  scopePaths: readonly string[] | null = null
): DeleteFolderBucket[] {
  const scope = scopePaths === null ? null : new Set(scopePaths);
  const byFolder = new Map<string, DeleteFolderBucket>();
  for (const group of groups) {
    // The Ref is read from the WHOLE group, never from the scoped subset: the
    // keeper a row is a duplicate "of" does not stop existing because it was
    // not selected, and a scope-narrowed lookup would silently drop the
    // basename out of every reason line.
    const ref = group.items.find((row) => row.similarity.kind === "ref");
    const refBasename = ref !== undefined ? ref.basename : null;
    // Read from the actual list of files, the same two checks as below.
    const refStays =
      ref !== undefined &&
      !(ref.user_decision === "delete" && (scope === null || scope.has(ref.file_path)));
    for (const row of group.items) {
      if (row.user_decision !== "delete") continue;
      if (scope !== null && !scope.has(row.file_path)) continue;
      let bucket = byFolder.get(row.folder);
      if (bucket === undefined) {
        bucket = { folder: row.folder, count: 0, bytes: 0, rows: [] };
        byFolder.set(row.folder, bucket);
      }
      bucket.count += 1;
      bucket.bytes += safeBytes(row.file_size_bytes);
      bucket.rows.push({
        path: row.file_path,
        basename: row.basename,
        bytes: safeBytes(row.file_size_bytes),
        similarity: row.similarity,
        action: row.action,
        same_file_as_ref: row.same_file_as_ref,
        refStays,
        // A Ref row that is itself marked delete does not describe itself as a
        // duplicate "of" anything — it gets the `reason_ref` phrasing below.
        refBasename: row.similarity.kind === "ref" ? null : refBasename,
        isInList: isListed(group),
      });
    }
  }
  return [...byFolder.values()].sort((a, b) =>
    a.folder < b.folder ? -1 : a.folder > b.folder ? 1 : 0
  );
}

/** A reason line. `lead`, when set, is a sentence the reader must not miss. */
export interface DeleteReason {
  lead?: string;
  text: string;
}

/**
 * The reason line for one row: why this file is on the delete list.
 *
 * It says what the row's badge says (`lib/similarityBadge.ts`). An identical copy
 * also says whether the Ref stays, so that nobody deletes the last copy believing
 * that another one remains; another version is never called a duplicate.
 */
export function deleteReason(
  row: Pick<
    DeleteConfirmRow,
    "similarity" | "refBasename" | "action" | "same_file_as_ref" | "refStays" | "isInList"
  >,
  t: TranslateFn
): DeleteReason {
  // Its group is not on the screen, so nothing can be said about it.
  if (row.isInList === false) {
    return { text: t("web.delete_confirm.reason_not_in_list", "Marked in another grouping.") };
  }
  const ref = row.refBasename;
  if (similarityBadgeState(row) === "identical" && ref !== null) {
    if (row.refStays) {
      return {
        text: t(
          "web.delete_confirm.reason_identical_stays",
          "Identical to {ref}, which stays on disk",
          { ref }
        ),
      };
    }
    return {
      lead: t("web.delete_confirm.reason_ref_goes", "The Ref does not stay either. "),
      text: t("web.delete_confirm.reason_identical", "Identical to {ref}", { ref }),
    };
  }
  return { text: otherReasonText(row, t) };
}

function otherReasonText(
  row: Pick<DeleteConfirmRow, "similarity" | "refBasename" | "action">,
  t: TranslateFn
): string {
  const { kind, percent } = row.similarity;
  const ref = row.refBasename;
  switch (kind) {
    case "ref":
      return t(
        "web.delete_confirm.reason_ref",
        "Group reference copy — the whole group is marked delete"
      );
    case "percent":
      if (row.action === "EXACT" && ref !== null && percent !== null) {
        return t(
          "web.delete_confirm.reason_version",
          "Different file: another version of {ref}, {percent}% match",
          { ref, percent: Math.round(percent) }
        );
      }
      if (percent !== null) {
        return t("web.delete_confirm.reason_near", "{percent}% match — same group", {
          percent: Math.round(percent),
        });
      }
      return t("web.delete_confirm.reason_near_generic", "Near match — same group");
    case "near_dup":
      return ref !== null
        ? t("web.delete_confirm.reason_near_dup", "Near-duplicate of {ref}", {
            ref,
          })
        : t("web.delete_confirm.reason_near_generic", "Near match — same group");
    case "passenger":
      return percent !== null
        ? t("web.delete_confirm.reason_linked", "Linked match, {percent}%*", {
            percent: Math.round(percent),
          })
        : t("web.delete_confirm.reason_linked_generic", "Linked match");
    case "none":
      return t(
        "web.delete_confirm.reason_none",
        "No comparable image — same group"
      );
    default: {
      // Exhaustiveness guard, same shape as lib/format.ts and
      // lib/similarityBadge.ts: a new SimilarityKind is a compile error here.
      const exhaustive: never = kind;
      throw new Error(`Unhandled similarity kind: ${String(exhaustive)}`);
    }
  }
}
