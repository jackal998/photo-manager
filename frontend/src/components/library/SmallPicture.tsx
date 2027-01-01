// The small picture of a photo. It is kept on this computer, so it is there without the drive too.

import { useState } from "react";

import { smallUrl } from "@/api/library";
import { endLoadOnLeave } from "@/lib/endLoad";
import type { Photo } from "@/lib/library/layout";
import { useLibraryText } from "./useLibraryText";

export function SmallPicture({ photo, isQuiet = false }: { photo: Photo; isQuiet?: boolean }) {
  const { t } = useLibraryText();
  const url = smallUrl(photo);
  const [failed, setFailed] = useState<string | null>(null);
  if (failed === url) {
    return isQuiet ? null : <span className="none">{t("web.library.no_picture", "No preview")}</span>;
  }
  return (
    <img src={url} alt="" draggable={false} decoding="async" ref={endLoadOnLeave} onError={() => setFailed(url)} />
  );
}
