// One picture, and the pictures of the pages before and after, read ahead.

import { useEffect, useState } from "react";

import { thumbnailUrl } from "@/api/client";
import type { PhotoFile } from "@/lib/simple/types";
import { useSimpleText } from "./useSimpleText";

/** The size the scan already made, so these are there at once. */
export const SMALL = 512;
export const LARGE = 1600;

export function PairPicture({ file, size = SMALL }: { file: PhotoFile; size?: number }) {
  const { say } = useSimpleText();
  const [failed, setFailed] = useState<string | null>(null);
  if (failed === file.path) return <span className="pic none">{say("see_nopicture")}</span>;
  return (
    <img
      className="pic"
      src={thumbnailUrl(file.path, size)}
      alt=""
      draggable={false}
      onError={() => setFailed(file.path)}
    />
  );
}

/** Reads pictures before they are shown. Those no longer wanted are given up. */
export function useReadAhead(files: readonly PhotoFile[], size: number): void {
  const wanted = files.map((file) => thumbnailUrl(file.path, size)).join("\n");
  useEffect(() => {
    const images = wanted === "" ? [] : wanted.split("\n").map((url) => Object.assign(new Image(), { src: url }));
    return () => {
      for (const image of images) if (!image.complete) image.src = "";
    };
  }, [wanted]);
}
