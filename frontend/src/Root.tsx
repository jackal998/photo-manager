// The screens of the app: all photos, the simple way to clean up, and the full screen ("All tools").
// Those that are not shown sleep: they keep their place and take no key.

import { Activity, useEffect, useState } from "react";

import App from "./App";
import { PhotosView } from "./components/library/PhotosView";
import { SimpleView, Wait } from "./components/simple/SimpleView";
import { useBeforeUnloadGuard } from "./hooks/useBeforeUnloadGuard";
import { useScanSSE } from "./hooks/useScanSSE";
import { useI18nStore } from "./i18n/useI18nStore";
import { useLibrary } from "./store/library";
import { followSearch, useSimple } from "./store/simple";
import { useAppStore } from "./store/useAppStore";

export default function Root() {
  const initI18n = useI18nStore((s) => s.initI18n);
  const [isTextReady, setIsTextReady] = useState(false);
  useEffect(() => void initI18n().finally(() => setIsTextReady(true)), [initI18n]);

  // A scan goes on, whichever screen is shown.
  useScanSSE(useAppStore((s) => s.scan.taskId));
  useBeforeUnloadGuard();
  useEffect(() => followSearch(), []);

  // After a scan there may be new photos.
  const isScanning = useAppStore((s) => s.scan.status === "running");
  useEffect(() => {
    if (!isScanning) void useLibrary.getState().open();
  }, [isScanning]);

  const isLibrary = useLibrary((s) => s.isShown);
  const view = useSimple((s) => s.view);
  const isAllBuilt = useSimple((s) => s.isAllBuilt);
  return (
    <>
      {isLibrary === null && isTextReady && (
        <div className="simple">
          <Wait />
        </div>
      )}
      {isLibrary === true && isTextReady && <PhotosView />}
      <Activity mode={isLibrary === false && view === "simple" ? "visible" : "hidden"}>
        <SimpleView isTextReady={isTextReady} />
      </Activity>
      {isAllBuilt && (
        <Activity mode={isLibrary === false && view === "all" ? "visible" : "hidden"}>
          <App />
        </Activity>
      )}
    </>
  );
}
