// The pictures of the open group, and the reading ahead for the next ones.

import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";

import { toDecideGroup, type ListIndex } from "@/lib/decide/listIndex";
import { nextLeft, type SeenHistory } from "@/lib/decide/navigation";
import { PictureLoader, type Picture } from "@/lib/decide/pictureLoader";
import { wantedPictures } from "@/lib/decide/pictures";
import type { DecideGroup, DecideRow } from "@/lib/decide/types";

export type GetPicture = (url: string) => Picture;

/** The two groups that open next if the user decides this one and the next. */
function groupsAhead(index: ListIndex, open: number | null): DecideGroup[] {
  if (open === null) return [];
  const first = nextLeft(index.order, index.isLeft, open);
  const second = first === null ? null : nextLeft(index.order, index.isLeft, first);
  return [first, second]
    .filter((number) => number !== null && number !== open)
    .map((number) => index.find(number as number))
    .filter((group) => group !== undefined)
    .map(toDecideGroup);
}

function groupBefore(index: ListIndex, history: SeenHistory | null): DecideGroup | null {
  const number = history?.seen[history.at - 1];
  const group = number === undefined ? undefined : index.find(number);
  return group === undefined ? null : toDecideGroup(group);
}

interface OpenPictures {
  index: ListIndex;
  groupNumber: number | null;
  history: SeenHistory | null;
  pictures: readonly DecideRow[];
  large: readonly string[];
  closeUp: readonly string[];
}

export function usePictures(open: OpenPictures): GetPicture {
  const [loader] = useState(() => new PictureLoader());
  const version = useSyncExternalStore(loader.subscribe, loader.getVersion);
  const { index, groupNumber, history, pictures, large, closeUp } = open;

  const around = useMemo(
    () => ({
      ahead: groupsAhead(index, groupNumber),
      before: groupBefore(index, history),
    }),
    [index, groupNumber, history]
  );
  useEffect(() => {
    loader.want(
      wantedPictures({ pictures, large, closeUp }, around.ahead, around.before)
    );
  }, [loader, around, pictures, large, closeUp]);
  useEffect(() => () => loader.want([]), [loader]);

  // A new function per version: what reads pictures through it renders again.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useCallback((url: string) => loader.get(url), [loader, version]);
}
