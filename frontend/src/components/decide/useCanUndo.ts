import { useAppStore } from "@/store/useAppStore";

/** There is a last decision, and it is not being taken back already. */
export function useCanUndo(): boolean {
  return useAppStore((s) => s.groupDecision !== null && !s.groupDecision.undoing);
}
