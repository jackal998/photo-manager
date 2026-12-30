// The question before an Execute. The app first looks where the files would go, which can
// take seconds. When all of them go to the Recycle Bin and no whole group goes, there is
// nothing to ask.

import { useCallback, useEffect, useRef, useState } from "react";

import { useTicks } from "@/components/simple/useTicks";
import { agreed as agreedTo, isOnlyBin, isShort } from "@/lib/simple/question";
import { lookBeforeExecute, type ExecuteQuestion } from "@/store/executeQuestion";
import { textOf } from "@/store/listOnScreen";
import { useAppStore } from "@/store/useAppStore";

interface Asked {
  /** Absent: the whole list. */
  scopePaths?: string[];
  /** The groups of which every file goes. */
  groupIds: string[];
  /** Null while the app looks. */
  found: ExecuteQuestion | null;
}

export function useExecuteQuestion() {
  const isDialogOpen = useAppStore((s) => s.execute.executeOpen);
  const executeDecisions = useAppStore((s) => s.executeDecisions);
  const [asked, setAsked] = useState<Asked | null>(null);
  const question = asked?.found?.question ?? null;
  const { ticked, onTick, forget } = useTicks(question);
  // A look that comes back after another press, or after Cancel, is about nothing any more.
  const turn = useRef(0);

  const cancel = useCallback(() => {
    turn.current += 1;
    setAsked(null);
    forget();
  }, [forget]);
  useEffect(() => {
    if (!isDialogOpen) cancel();
  }, [isDialogOpen, cancel]);

  const ask = useCallback(
    async (scopePaths: string[] | undefined, groupIds: string[]) => {
      const now = (turn.current += 1);
      const scope = scopePaths === undefined ? {} : { scopePaths };
      useAppStore.setState((s) => ({ execute: { ...s.execute, executeError: null } }));
      forget();
      setAsked({ ...scope, groupIds, found: null });
      try {
        const found = await lookBeforeExecute(scopePaths);
        if (now !== turn.current) return;
        if (found !== null && (groupIds.length > 0 || !isOnlyBin(found.question))) {
          setAsked({ ...scope, groupIds, found });
          return;
        }
        setAsked(null);
        if (found !== null) void executeDecisions({ ...scope, agreed: found.agreed });
      } catch (error) {
        if (now !== turn.current) return;
        // Nobody knows where the files would go, so nothing goes.
        setAsked(null);
        useAppStore.setState((s) => ({ execute: { ...s.execute, executeError: textOf(error) } }));
      }
    },
    [executeDecisions, forget]
  );

  // Back from the window of the Recycle Bin: there may be room now.
  const isWaiting = question !== null && isShort(question);
  useEffect(() => {
    if (asked === null || !isWaiting) return undefined;
    const look = () => {
      const now = (turn.current += 1);
      lookBeforeExecute(asked.scopePaths).then(
        (found) => now === turn.current && found !== null && setAsked({ ...asked, found }),
        () => undefined
      );
    };
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [asked, isWaiting]);

  const confirm = useCallback(() => {
    if (asked === null || asked.found === null) return;
    const { goneDrives } = agreedTo(asked.found.question, ticked);
    const scope = asked.scopePaths === undefined ? {} : { scopePaths: asked.scopePaths };
    const { agreed } = asked.found;
    cancel();
    void executeDecisions({ ...scope, agreed, ...(goneDrives.length > 0 ? { forGood: goneDrives } : {}) });
  }, [asked, ticked, cancel, executeDecisions]);

  return {
    ask,
    cancel,
    confirm,
    /** From the press until the answer is known or the question is closed. */
    isBusy: asked !== null,
    isLooking: asked !== null && asked.found === null,
    /** A whole group is asked about at once; the rest when the app has looked. */
    isOpen: asked !== null && (asked.groupIds.length > 0 || asked.found !== null),
    groupIds: asked?.groupIds ?? [],
    scopePaths: asked?.scopePaths ?? null,
    places: { question, ticked, onTick },
  };
}
