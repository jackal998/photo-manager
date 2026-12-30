// "Decide one by one" in the status strip: the way into the view for a hand on
// the mouse. It names the key that does the same in the list.

import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";
import { MAIN_STATUS_DECIDE } from "@/testids";
import { Keycap } from "./parts";
import { useDecideText } from "./useDecideText";

/** The group of the row or header the user chose last. */
function groupAtCursor(): number | null {
  const { preview, manifest } = useAppStore.getState();
  if (preview.selectedGroupId !== null) return preview.selectedGroupId;
  const path = preview.selectedFilePath;
  if (path === null) return null;
  const group = manifest.groups.find((g) => g.items.some((row) => row.file_path === path));
  return group?.group_number ?? null;
}

/**
 * It begins with the group that frees the most, or shows that none is left. While the list
 * shows the decided groups or the similar photos only, it opens the one at the cursor, as
 * Enter in the list always does.
 *
 * In a narrow window the strip has no room for it: the summary would vanish and
 * the last switch be cut off. So first the key goes, then the button; Enter in
 * the list opens the view at any width.
 *
 * @param disabled The round it would start has no group.
 */
export function OpenButton({ disabled }: { disabled: boolean }) {
  const { say } = useDecideText();
  const open = useDecideView((s) => s.open);
  // The view does not open then: these groups may be about to go.
  const isLoading = useAppStore((s) => s.manifest.loading);
  return (
    <button
      type="button"
      data-testid={MAIN_STATUS_DECIDE}
      disabled={disabled || isLoading}
      onClick={() => {
        const { similarOnly, handledOnly } = useAppStore.getState().resultView;
        open(similarOnly || handledOnly ? groupAtCursor() : null, similarOnly ? "similar" : "left");
      }}
      className={
        "inline-flex h-[24px] flex-shrink-0 items-center gap-2 whitespace-nowrap rounded-[8px] " +
        "border border-warm bg-panel pl-[10px] pr-[5px] text-[12px] font-semibold leading-none " +
        "max-[1400px]:pr-[10px] max-[1120px]:hidden " +
        "text-warm-hover hover:bg-panel-hover disabled:opacity-40 " +
        "focus:outline-none focus-visible:ring-2 focus-visible:ring-warm"
      }
    >
      {say("list.open")}
      <Keycap className="h-4 min-w-4 px-1 text-[10.5px] max-[1400px]:hidden">Enter</Keycap>
    </button>
  );
}
