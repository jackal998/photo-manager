// One picture, and the pictures of the pages before and after, read ahead.

import { useEffect, useState, type ReactNode } from "react";

import { thumbnailUrl } from "@/api/client";
import { StillImage } from "@/components/StillImage";
import { endLoadOnLeave } from "@/lib/endLoad";
import type { PhotoFile } from "@/lib/simple/types";
import { Glyph } from "./parts";
import { useSimpleText } from "./useSimpleText";

/** The size the scan already made, so these are there at once. */
export const SMALL = 512;
export const LARGE = 1600;

interface PairPictureProps {
  file: PhotoFile;
  /** What stands there without a picture. */
  fallback?: ReactNode;
}

export function PairPicture({ file, fallback }: PairPictureProps) {
  const { say } = useSimpleText();
  return (
    <StillImage
      className="pic"
      src={thumbnailUrl(file.path, SMALL)}
      alt=""
      draggable={false}
      fallback={
        fallback ?? <span className="pic none">{file.video ? <Glyph name="play" /> : say("see_nopicture")}</span>
      }
    />
  );
}

/** The small picture at once, and the large one over it when that is read. */
export function LargePicture({ file }: { file: PhotoFile }) {
  const [shown, setShown] = useState<string | null>(null);
  const url = thumbnailUrl(file.path, LARGE);
  return (
    <>
      {shown !== url && <PairPicture file={file} />}
      <img
        className="pic"
        src={url}
        alt=""
        draggable={false}
        style={{ visibility: shown === url ? "visible" : "hidden" }}
        ref={endLoadOnLeave}
        onLoad={() => setShown(url)}
      />
    </>
  );
}

/** Pictures that are read ahead at a time. More would hold up the ones in view. */
const AT_ONCE = 2;

/** Reads `ahead` when the pictures of `here` are there. Those no longer wanted are given up. */
export function useReadAhead(here: readonly PhotoFile[], ahead: readonly PhotoFile[], size: number): void {
  const urls = (files: readonly PhotoFile[]) => files.map((file) => thumbnailUrl(file.path, size)).join("\n");
  const first = urls(here);
  const then = urls(ahead);
  useEffect(() => {
    let isWanted = true;
    const images = new Set<HTMLImageElement>();
    const read = (url: string) =>
      new Promise<void>((done) => {
        const image = new Image();
        images.add(image);
        image.onload = image.onerror = () => {
          images.delete(image);
          done();
        };
        image.src = url;
      });
    const left = then.split("\n").filter((url) => url !== "");
    const readLeft = async () => {
      for (let url = left.shift(); isWanted && url !== undefined; url = left.shift()) await read(url);
    };
    // The browser asks only once for a picture that is on the page already.
    void Promise.all(first.split("\n").filter((url) => url !== "").map(read)).then(() => {
      for (let one = 0; one < AT_ONCE; one += 1) void readLeft();
    });
    return () => {
      isWanted = false;
      for (const image of images) {
        image.onload = image.onerror = null;
        image.src = "";
      }
    };
  }, [first, then]);
}
