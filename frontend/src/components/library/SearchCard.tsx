// A photo that was found, and what the user says about it: this kind, or not this kind.

import { memo } from "react";

import type { Photo } from "@/lib/library/layout";
import type { Choice } from "@/lib/library/rounds";
import { NEAR } from "@/lib/library/turns";
import { useSearch } from "@/store/search";
import { SEARCH_ALIKE, SEARCH_CARD, SEARCH_LARGER, SEARCH_NOT } from "@/testids";
import { SmallPicture } from "./SmallPicture";
import { useLibraryText } from "./useLibraryText";

interface SearchCardProps {
  photo: Photo;
  choice: Choice;
  /** So many that look nearly the same are folded behind it. */
  alike?: number;
  isNew?: boolean;
  isPlaceUnknown?: boolean;
  /** How far in time it is from a picked one. */
  minutes?: number;
  onLarger(number: number): void;
}

export const SearchCard = memo(function SearchCard(props: SearchCardProps) {
  const { photo, choice, alike = 0, isNew = false, isPlaceUnknown = false, minutes, onLarger } = props;
  const { t, count, date } = useLibraryText();
  const { choose, unfold } = useSearch.getState();
  const isRight = choice === "right";
  const isWrong = choice === "wrong";
  const apart =
    minutes === undefined
      ? []
      : minutes < 1
        ? [t("web.search.same_moment", "at the same moment")]
        : minutes < 60
          ? [t("web.search.minutes_apart", "{n} min apart", { n: count(Math.round(minutes)) })]
          : [t("web.search.hours_apart", "{n} h apart", { n: count(Math.round(minutes / 60)) })];
  const says = [
    photo.day === "" ? t("web.library.undated", "No date") : date(photo.day),
    ...apart,
    ...(isPlaceUnknown ? [t("web.search.somewhere", "place unknown")] : []),
  ];
  return (
    <figure className="hit" data-choice={choice} data-testid={SEARCH_CARD} data-number={photo.number}>
      <button
        type="button"
        className="shot"
        aria-pressed={isRight}
        aria-label={`${t("web.search.want", "This kind")}, ${says.join(", ")}`}
        onClick={() => choose(photo.number, isRight ? "out" : "right")}
      >
        <SmallPicture photo={photo} rank={NEAR} />
        <span className="want">{isRight ? t("web.search.picked", "✓ Picked") : t("web.search.want", "This kind")}</span>
        {isNew && <span className="new">{t("web.search.new", "New here")}</span>}
        {photo.isVideo && <span className="sign">▶</span>}
      </button>
      <figcaption>{says.join(" · ")}</figcaption>
      <div className="acts">
        <button
          type="button"
          className="bt sm"
          aria-pressed={isWrong}
          data-testid={SEARCH_NOT}
          onClick={() => choose(photo.number, isWrong ? "out" : "wrong")}
        >
          {t("web.search.not", "Not this kind")}
        </button>
        <button type="button" className="bt sm" data-testid={SEARCH_LARGER} onClick={() => onLarger(photo.number)}>
          {t("web.search.larger", "Larger")}
        </button>
        {alike > 0 && (
          <button type="button" className="bt sm" data-testid={SEARCH_ALIKE} onClick={() => unfold(photo.number)}>
            {t("web.search.alike", "{n} more nearly the same", { n: count(alike) })}
          </button>
        )}
      </div>
    </figure>
  );
});
