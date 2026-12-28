// The title and the button of the question before files go.

import type { Say } from "@/lib/simple/format";
import type { Agreed, Question } from "@/lib/simple/question";

export function titleOf({ mode, files, waiting }: Question, say: Say): string {
  if (files === 0) return say(waiting.length > 0 ? "conf_full_h" : "conf_not_h");
  if (mode === "multi") return say("conf_multi_h");
  return say(({ bin: "conf_bin_h", nas: "conf_nas_h", gone: "conf_gone_h" } as const)[mode], { n: files });
}

export function yesOf({ mode, files }: Question, yes: Pick<Agreed, "files" | "forGood">, say: Say): string {
  if (files === 0 || mode === "bin") return say("conf_bin_yes");
  if (mode === "nas") return say("conf_nas_yes");
  if (mode === "gone" || (yes.forGood > 0 && yes.files === yes.forGood)) return say("conf_gone_yes", { n: yes.files });
  return yes.forGood > 0
    ? say("conf_multi_yes2", { n: yes.files, m: yes.forGood })
    : say("conf_multi_yes", { n: yes.files });
}
