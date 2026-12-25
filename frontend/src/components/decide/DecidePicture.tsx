// One picture in its own shape on the dark ground: never cropped, never dimmed.

import type { Shown } from "@/lib/decide/pictures";
import { cn } from "@/lib/utils";
import { useDecideText } from "./useDecideText";

interface DecidePictureProps {
  shown: Shown;
  alt: string;
  /** In the strip: a file that cannot be read shows a sign, not a sentence. */
  isSmall?: boolean;
  className?: string;
}

function CannotShow({ isSmall }: { isSmall: boolean }) {
  const { say } = useDecideText();
  const words = say("picture.cannot_show");
  return isSmall ? (
    <span role="img" aria-label={words} title={words} className="text-[18px] text-white">
      ?
    </span>
  ) : (
    <span className="px-3 text-center text-[13px] text-white">{words}</span>
  );
}

export function DecidePicture({ shown, alt, isSmall = false, className }: DecidePictureProps) {
  if (shown.state === "loading") return null;
  if (shown.state === "failed") return <CannotShow isSmall={isSmall} />;
  return (
    <img
      src={shown.url}
      alt={alt}
      draggable={false}
      // The loader has decoded it: paint it with the text around it, not later.
      decoding="sync"
      className={cn("h-full w-full object-contain", className)}
    />
  );
}
