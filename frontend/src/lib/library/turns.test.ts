import { describe, expect, it } from "vitest";

import { IN_VIEW, NEAR, Turn, VIDEO_IN_VIEW, VIDEO_NEAR } from "./turns";

/** Asks for pictures in the order of the page, and tells which were started. */
function page(ranks: Record<string, number>) {
  const started: string[] = [];
  const turns = new Map(Object.keys(ranks).map((name) => [name, new Turn(() => started.push(name))]));
  for (const [name, turn] of turns) turn.want(ranks[name]);
  const end = async (...names: string[]) => {
    for (const name of names) turns.get(name)!.end();
    await Promise.resolve();
  };
  return { started, turns, end, leave: () => end(...turns.keys()) };
}

describe("the order of the small pictures", () => {
  it("is photos in view, videos in view, then what nobody sees", async () => {
    const shown = page({ above: NEAR, aboveVideo: VIDEO_NEAR, film: VIDEO_IN_VIEW, a: IN_VIEW, b: IN_VIEW, c: IN_VIEW, d: IN_VIEW, film2: VIDEO_IN_VIEW, film3: VIDEO_IN_VIEW });
    expect(shown.started).toEqual(["a", "b", "c", "d"]);
    await Promise.resolve();
    expect(shown.started.slice(4)).toEqual(["film", "film2", "film3"]);
    await shown.end("film");
    expect(shown.started.slice(7)).toEqual(["above"]);
    await shown.end("above");
    expect(shown.started.slice(8)).toEqual(["aboveVideo"]);
    await shown.leave();
  });

  it("gives the room of the photos that are there to the others", async () => {
    const shown = page({ a: IN_VIEW, b: IN_VIEW, v1: VIDEO_IN_VIEW, v2: VIDEO_IN_VIEW, v3: VIDEO_IN_VIEW, v4: VIDEO_IN_VIEW, v5: VIDEO_IN_VIEW, v6: VIDEO_IN_VIEW, v7: VIDEO_IN_VIEW });
    await Promise.resolve();
    expect(shown.started).toEqual(["a", "b", "v1", "v2", "v3", "v4"]);
    await shown.end("a", "b");
    expect(shown.started.slice(6)).toEqual(["v5", "v6"]);
    await shown.leave();
  });

  it("changes when a picture comes into view or leaves the page", async () => {
    const shown = page({ v1: VIDEO_NEAR, v2: VIDEO_NEAR, v3: VIDEO_NEAR, v4: VIDEO_NEAR, v5: VIDEO_NEAR, v6: VIDEO_NEAR, gone: NEAR, late: VIDEO_NEAR, late2: VIDEO_NEAR });
    shown.turns.get("gone")!.end();
    await Promise.resolve();
    expect(shown.started).toEqual(["v1", "v2", "v3", "v4", "v5", "v6"]);
    shown.turns.get("late2")!.want(IN_VIEW);
    expect(shown.started.at(-1)).toBe("late2");
    await shown.leave();
    expect(shown.started).not.toContain("gone");
  });
});
