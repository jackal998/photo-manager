// The texts of the view: from the catalog, and in English until it is loaded.

import { useT } from "@/i18n/useT";
import { ENGLISH, LIST_ENGLISH, type TextKey } from "@/lib/decide/english";
import { renderText, type Text } from "@/lib/decide/text";

const ALL_ENGLISH: Readonly<Record<string, string>> = { ...ENGLISH, ...LIST_ENGLISH };

export interface DecideTexts {
  say(key: TextKey, params?: Record<string, string | number>): string;
  /** A text the logic made, with the texts inside it. */
  render(value: Text): string;
}

export function useDecideText(): DecideTexts {
  const t = useT();
  return {
    say: (key, params) => t(`web.decide.${key}`, ENGLISH[`web.decide.${key}`], params),
    render: (value) =>
      renderText(value, (key, params) => t(key, ALL_ENGLISH[key] ?? key, params)),
  };
}
