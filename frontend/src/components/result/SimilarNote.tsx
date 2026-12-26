// The line above the list while "Similar photos" is on: what these are, and that
// nothing has to be done.

import { useT } from "@/i18n/useT";
import { useAppStore } from "@/store/useAppStore";
import { MAIN_SIMILAR_NOTE } from "@/testids";

export function SimilarNote() {
  const t = useT();
  const isOn = useAppStore((s) => s.resultView.similarOnly ?? false);
  if (!isOn) return null;
  return (
    <p
      data-testid={MAIN_SIMILAR_NOTE}
      className="flex min-h-9 flex-shrink-0 items-center gap-2 border-b border-hairline bg-panel px-4 py-1.5 text-[13px] leading-5 text-ink"
    >
      <span aria-hidden="true">◷</span>
      {t(
        "web.status.similar_note",
        "Photos taken at different moments. The app suggests to keep them all. Nothing to do here, unless you want to choose yourself."
      )}
    </p>
  );
}
