// What becomes of the files that an Execute would delete, asked before it.

import { postExecuteQuestion } from "../api/client";
import { listState } from "../lib/listState";
import { questionOfExecute, type Question } from "../lib/simple/question";
import { useAppStore } from "./useAppStore";
import { writesOnTheirWay } from "./writeQueue";

export interface ExecuteQuestion {
  question: Question;
  /** `listState` of the list it is about: the answer covers no other. */
  agreed: number;
}

/** @param scopePaths as `executeDecisions` gets them. Null: no list is open. */
export async function lookBeforeExecute(scopePaths?: string[]): Promise<ExecuteQuestion | null> {
  const { path } = useAppStore.getState().manifest;
  if (path === null) return null;
  // The server counts the marks in the list file.
  await writesOnTheirWay(path);
  const agreed = listState(useAppStore.getState().manifest.groups);
  const { drives } = await postExecuteQuestion({ manifest_path: path, scope_paths: scopePaths ?? null });
  return { question: questionOfExecute(drives), agreed };
}
