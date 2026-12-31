// The small picture of a file. For a video that the server has none of, the first picture
// that the browser takes itself.

import { useEffect, useState } from "react";

import { askForStill, videoOfUrl } from "@/lib/videoStill";

interface Still {
  /** Null: there is no picture, or none yet. The place then shows its own tile. */
  src: string | null;
  onError(): void;
}

export function useStill(url: string): Still {
  const [failed, setFailed] = useState<string | null>(null);
  const [taken, setTaken] = useState<{ url: string; src: string | null } | null>(null);
  const hasFailed = failed === url;
  useEffect(() => {
    const video = hasFailed ? videoOfUrl(url) : null;
    if (video === null) return;
    return askForStill(video, (src) => setTaken({ url, src }));
  }, [hasFailed, url]);
  const own = taken?.url === url ? taken.src : null;
  return {
    src: hasFailed ? own : url,
    onError: () => (hasFailed ? setTaken({ url, src: null }) : setFailed(url)),
  };
}
