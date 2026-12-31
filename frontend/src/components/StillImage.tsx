// The small picture of a file, or a tile of ours when there is none.

import type { ComponentProps, ReactNode } from "react";

import { useStill } from "@/hooks/useStill";
import { videoOfUrl } from "@/lib/videoStill";

interface StillImageProps extends Omit<ComponentProps<"img">, "src" | "onError"> {
  src: string;
  /** Instead of the sign for a video. */
  fallback?: ReactNode;
}

export function StillImage({ src: url, fallback, ...rest }: StillImageProps) {
  const { src, onError } = useStill(url);
  if (src !== null) return <img {...rest} src={src} onError={onError} />;
  if (fallback !== undefined) return fallback;
  // The name stands beside it, so a screen reader needs no more.
  return videoOfUrl(url) === null ? null : (
    <span
      aria-hidden="true"
      data-thumb-fallback="video"
      className="flex h-full w-full items-center justify-center text-[12px] leading-none text-ink-hairline"
    >
      ▷
    </span>
  );
}
