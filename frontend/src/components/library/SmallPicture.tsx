// The small picture of a photo. It is kept on this computer, so it is there without the drive too.

import { useState } from "react";

import { smallUrl } from "@/api/library";
import { endLoadOnLeave } from "@/lib/endLoad";
import type { Photo } from "@/lib/library/layout";
import { useLibrary } from "@/store/library";
import { useLibraryText } from "./useLibraryText";

export function SmallPicture({ photo, isQuiet = false }: { photo: Photo; isQuiet?: boolean }) {
  const { t } = useLibraryText();
  const url = smallUrl(photo);
  // ``tries``: of the library when it failed first. ``key``: the image that is drawn is the so-manieth.
  const [last, setLast] = useState({ url, tries: 0, key: 0, isFailed: false });
  const isFailed = last.isFailed && last.url === url;
  // So only those that failed are drawn again when there is hope.
  const tries = useLibrary((s) => (isFailed ? s.tries : 0));
  const key = isFailed ? tries - last.tries : last.key;
  return (
    <>
      {isFailed && !isQuiet && <span className="none">{t("web.library.no_picture", "No preview")}</span>}
      <img
        key={key}
        src={url}
        alt=""
        draggable={false}
        decoding="async"
        style={isFailed ? { display: "none" } : undefined}
        ref={endLoadOnLeave}
        onLoad={() => isFailed && setLast({ url, tries: 0, key, isFailed: false })}
        onError={() => isFailed || setLast({ url, tries: useLibrary.getState().tries - key, key, isFailed: true })}
      />
    </>
  );
}
