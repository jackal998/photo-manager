// Which small pictures are asked for first. A browser asks for six at a time, and one that is not made yet can take
// seconds: a large video, a file on a slow drive. Those that nobody sees must not stand in front of those in view.

const AT_ONCE = 6;
// However slow the photos in view are, the videos beside them come too.
const FOR_OTHERS = 3;

/** In the order they are asked for. A photo in view never waits. */
export const IN_VIEW = 0;
export const VIDEO_IN_VIEW = 1;
export const NEAR = 2;
export const VIDEO_NEAR = 3;

const waiting = new Set<Turn>();
const running = new Set<Turn>();
let isPlanned = false;

/** One picture, from the moment it is wanted until it is there, has failed or has left the page. */
export class Turn {
  private rank = VIDEO_NEAR;
  private isOver = false;

  constructor(private readonly start: () => void) {}

  want(rank: number): void {
    this.rank = rank;
    if (this.isOver || running.has(this)) return;
    if (rank === IN_VIEW) this.run();
    else {
      waiting.add(this);
      plan();
    }
  }

  end(): void {
    this.isOver = true;
    waiting.delete(this);
    if (running.delete(this)) plan();
  }

  private run(): void {
    waiting.delete(this);
    running.add(this);
    this.start();
  }

  static next(): void {
    isPlanned = false;
    let others = [...running].filter((one) => one.rank !== IN_VIEW).length;
    const room = Math.max(FOR_OTHERS, AT_ONCE - (running.size - others));
    for (const one of [...waiting].sort((a, b) => a.rank - b.rank)) {
      if (others >= room) return;
      others += 1;
      one.run();
    }
  }
}

/** After all tiles of this moment have said what they are. */
function plan(): void {
  if (isPlanned) return;
  isPlanned = true;
  queueMicrotask(Turn.next);
}
