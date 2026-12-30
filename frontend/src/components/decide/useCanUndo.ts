import { canTakeBack } from "@/lib/decide/session";
import { canGoBack } from "@/store/decideGoOn";
import { useDecideView } from "@/store/decideView";
import { useAppStore } from "@/store/useAppStore";

/** There is a last decision, and it is not being taken back already; or nothing was
 *  decided since the way of grouping was changed from here. */
export function useCanUndo(): boolean {
  const cameFrom = useDecideView((s) => s.cameFrom);
  return useAppStore(
    (s) => canGoBack(cameFrom, s) || canTakeBack(s.groupDecision)
  );
}
