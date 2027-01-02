// Words, numbers and dates of the library, in the language of the page.

import { useMemo } from "react";

import { useI18nStore } from "@/i18n/useI18nStore";
import { useT } from "@/i18n/useT";

export function useLibraryText() {
  const t = useT();
  const locale = useI18nStore((s) => s.locale).replace("_", "-");
  const formats = useMemo(() => {
    const day = { month: "long", day: "numeric", weekday: "long" } as const;
    return {
      number: new Intl.NumberFormat(locale),
      thisYear: new Intl.DateTimeFormat(locale, day),
      year: new Intl.DateTimeFormat(locale, { ...day, year: "numeric" }),
      short: new Intl.DateTimeFormat(locale, { year: "numeric", month: "short", day: "numeric" }),
      time: new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }),
    };
  }, [locale]);

  const dateOf = (iso: string) => {
    const [year, month, day] = iso.slice(0, 10).split("-").map(Number);
    return new Date(year, month - 1, day);
  };
  const dayOf = (iso: string, isWithYear: boolean) => {
    const date = dateOf(iso);
    const isNow = !isWithYear && date.getFullYear() === new Date().getFullYear();
    return (isNow ? formats.thisYear : formats.year).format(date);
  };
  return {
    t,
    count: (number: number) => formats.number.format(number),
    items: (number: number) =>
      number === 1 ? t("web.library.item", "1 item") : t("web.library.items", "{n} items", { n: formats.number.format(number) }),
    /** "12月24日 星期四"; with the year when it is not this one. */
    day: (iso: string) => dayOf(iso, false),
    /** As short as it can be with the year. */
    date: (iso: string) => formats.short.format(dateOf(iso)),
    /** With the year and the time. */
    moment: (iso: string) => `${dayOf(iso, true)} ${formats.time.format(new Date(iso))}`,
  };
}
