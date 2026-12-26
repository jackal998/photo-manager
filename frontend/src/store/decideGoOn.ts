// When no group is left in one way of grouping: go on in a wider one, and the way back.
//
// A user who went through the stricter way is done; the wider one brings the photos of a
// burst together, to compare them. It opens at the first group that is new there. Undo
// goes back to where the button was, until something is decided.
import type { Group } from "../api/types";
import type { ListIndex, Round } from "../lib/decide/listIndex";
import { firstLeft } from "../lib/decide/navigation";
import {
  notRegroupedMessage,
  openSummary,
  regroupedMessage,
  type Session,
} from "../lib/decide/session";
import { isKnownWay, newSimilar, type GroupingWay } from "../lib/regroup";
import type { AppStore, ResultViewState } from "./types";
import { useAppStore } from "./useAppStore";

type Switches = Pick<ResultViewState, "needsLookOnly" | "handledOnly" | "similarOnly">;

/** Where the button was. */
export interface From {
  list: string;
  way: string | undefined;
  to: GroupingWay;
  groups: readonly Group[];
  switches: Switches;
  /** The round whose last page it was on; null: it was in the list. */
  round: Round | null;
  /** The last decision that can be undone right after the change, which can drop one. */
  decision: number | null;
}

interface View {
  session(): Session;
  step(change: (now: Session) => Session): void;
  open(groupNumber: number | null, round: Round): void;
  close(): void;
  index(round?: Round): ListIndex;
  openFirstLeft(session: Session): Session;
  cameFrom(): From | null;
  setCameFrom(from: From | null): void;
}

const app = () => useAppStore.getState();

/** The list is as "Go on" made it, and nothing was decided since. */
export function canGoBack(from: From | null, now: AppStore): from is From {
  return (
    from !== null &&
    from.list === now.manifest.path &&
    from.to === now.manifest.grouping &&
    from.decision === (now.groupDecision?.id ?? null)
  );
}

export function createGoOn(view: View) {
  function show(before: Omit<From, "decision">): From {
    const left = view.index("left");
    const asked = firstLeft(left.order, left.isLeft);
    const round: Round = asked === null ? "similar" : "left";
    const { groups, confirmBelow } = app().manifest;
    const news = asked === null ? newSimilar(before.groups, groups, confirmBelow ?? "high") : [];
    // The list behind the view shows what the view goes through.
    if (round === "similar") app().setSimilarOnly(true);
    view.open(asked ?? news[0]?.group_number ?? null, round);
    view.step((now) => ({ ...now, message: regroupedMessage(before.to, round), note: null }));
    const from = { ...before, decision: app().groupDecision?.id ?? null };
    view.setCameFrom(from);
    return from;
  }

  /** The page or the list with the button again. The groups come back on their own. */
  function goBack({ switches, round }: From): void {
    view.setCameFrom(null);
    useAppStore.setState((state) => {
      Object.assign(state.resultView, switches);
    });
    if (round === null) view.close();
    else view.step((now) => ({ ...openSummary(now), round, message: null }));
  }

  /** The way of grouping is not what was asked for. The list says it itself. */
  function tellNotDone(): void {
    if (!view.session().isOpen) return;
    const isKnown = !app().manifest.error?.startsWith("Grouping not known");
    view.step((open) => {
      const isLeft = open.group !== null && view.index().isLeft(open.group);
      const shown = isLeft ? open : view.openFirstLeft(open);
      return { ...shown, message: notRegroupedMessage(isKnown), note: null };
    });
  }

  return {
    async goOnWith(to: GroupingWay): Promise<void> {
      const { manifest, resultView, changeGrouping } = app();
      const { path: list, grouping: way, groups } = manifest;
      if (list === null || manifest.loading) return;
      const { needsLookOnly, handledOnly, similarOnly } = resultView;
      const { isOpen, round, opening } = view.session();
      const before = {
        list,
        way,
        to,
        groups,
        switches: { needsLookOnly, handledOnly, similarOnly },
        round: isOpen ? round : null,
      };
      const isThere = () => app().manifest.grouping === to;
      const saving = changeGrouping(to);
      const shown = isThere() ? show(before) : null;
      await saving;
      if (app().manifest.path !== list) return;
      if (!isThere()) {
        if (shown !== null && view.cameFrom() === shown) goBack(shown);
        tellNotDone();
      } else if (shown === null && view.session().opening === opening) {
        // The user has gone nowhere else meanwhile.
        show(before);
      }
    },

    /** Takes "Go on" back. False: something was decided since, or it was not used. */
    undo(): boolean {
      const from = view.cameFrom();
      if (!canGoBack(from, app()) || !isKnownWay(from.way)) return false;
      const { way, list } = from;
      const saving = app().changeGrouping(way, true);
      goBack(from);
      void saving.then(() => {
        const { path, grouping } = app().manifest;
        if (path === list && grouping !== way) tellNotDone();
      });
      return true;
    },
  };
}
