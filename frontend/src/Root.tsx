// The two screens of the app: the simple way, and the full screen ("All tools").
// The one that is not shown sleeps: it keeps its place and takes no key.

import { Activity, useEffect, useState } from "react";

import App from "./App";
import { SimpleView } from "./components/simple/SimpleView";
import { useBeforeUnloadGuard } from "./hooks/useBeforeUnloadGuard";
import { useScanSSE } from "./hooks/useScanSSE";
import { useI18nStore } from "./i18n/useI18nStore";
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

  const view = useSimple((s) => s.view);
  const isAllBuilt = useSimple((s) => s.isAllBuilt);
  return (
    <>
      <Activity mode={view === "simple" ? "visible" : "hidden"}>
        <SimpleView isTextReady={isTextReady} />
      </Activity>
      {isAllBuilt && (
        <Activity mode={view === "all" ? "visible" : "hidden"}>
          <App />
        </Activity>
      )}
    </>
  );
}
