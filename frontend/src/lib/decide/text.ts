// A text as data: a translation key and its values. A value may be a text
// itself ("1 file + 1 clip"), because each part has its own singular, its own
// clips, and another word in Chinese. The caller turns it into words.

export interface Text {
  key: string;
  params: Readonly<Record<string, string | number | Text>>;
}

export type Translate = (
  key: string,
  params: Record<string, string | number>
) => string;

export function text(key: string, params: Text["params"] = {}): Text {
  return { key: `web.decide.${key}`, params };
}

/** Inner texts first, then the sentence around them. */
export function renderText(value: Text, translate: Translate): string {
  const params = Object.fromEntries(
    Object.entries(value.params).map(([name, param]) => [
      name,
      typeof param === "object" ? renderText(param, translate) : param,
    ])
  );
  return translate(value.key, params);
}
