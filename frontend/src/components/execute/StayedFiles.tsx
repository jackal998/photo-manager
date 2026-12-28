// The files that Execute left where they are because of their Recycle Bin, and what the user
// can do about it. They keep their mark (core/app_service/bin_room.py has the reasons).

import { useT } from "@/i18n/useT";
import { EXECUTE_RESULT_STAYED } from "@/testids";

const REASONS = ["no_room", "no_bin", "away"] as const;

export const staysForItsBin = ([, reason]: readonly [string, string]): boolean =>
  (REASONS as readonly string[]).includes(reason);

export function StayedFiles({ files }: { files: readonly [string, string][] }) {
  const t = useT();
  const words = {
    no_room: t(
      "web.execute_dialog.stayed.no_room",
      "They did not fit in the Recycle Bin. Empty it when you need nothing in it any more, then execute again."
    ),
    no_bin: t(
      "web.execute_dialog.stayed.no_bin",
      "Their drive has no recycle bin, or it is turned off by now. There they would have been gone for good, and you did not agree to that."
    ),
    away: t(
      "web.execute_dialog.stayed.away",
      "Their drive did not answer. Try again when it is there."
    ),
  };
  if (files.length === 0) return null;
  return (
    <div
      data-testid={EXECUTE_RESULT_STAYED}
      className="rounded-[8px] border border-caution-line border-l-[3px] bg-caution-bg px-[12px] py-[10px] text-[13px] leading-[1.5] text-caution-ink"
    >
      <p className="font-medium">
        <span aria-hidden="true" className="mr-2 text-[12px]">
          ▲
        </span>
        {t("web.execute_dialog.stayed.title", "Not deleted: {n}. They stay where they are and keep their mark.", {
          n: files.length,
        })}
      </p>
      {REASONS.map((reason) => {
        const paths = files.filter(([, why]) => why === reason).map(([path]) => path);
        return (
          paths.length > 0 && (
            <div key={reason} className="mt-1">
              <p>{words[reason]}</p>
              <ul className="max-h-40 list-disc overflow-y-auto pl-5">
                {paths.map((path) => (
                  <li key={path} className="break-all">
                    {path}
                  </li>
                ))}
              </ul>
            </div>
          )
        );
      })}
    </div>
  );
}
