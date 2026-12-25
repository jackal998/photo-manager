// Reads the pictures of the view ahead of time.
//
// The view says which pictures it wants, the most urgent first. A picture counts
// as read when it can be painted at once: loaded and decoded. One that is no
// longer wanted is dropped, also in the middle of loading, because the browser
// runs only six requests at a time and the next group must not wait for the last.

import type { Size } from "./arrange";

export type Picture =
  | { state: "loading" }
  | { state: "ready"; size: Size }
  | { state: "failed" };

interface Entry {
  image: HTMLImageElement;
  picture: Picture;
}

const LOADING: Picture = { state: "loading" };

export class PictureLoader {
  private readonly entries = new Map<string, Entry>();
  private readonly listeners = new Set<() => void>();
  private version = 0;

  /** Only these pictures are kept; the ones that are new start in this order. */
  want(urls: readonly string[]): void {
    const wanted = new Set(urls);
    for (const [url, entry] of this.entries) {
      if (wanted.has(url)) continue;
      this.entries.delete(url);
      // Ends a request that is still running.
      if (entry.picture.state === "loading") entry.image.src = "";
    }
    for (const url of wanted) {
      if (!this.entries.has(url)) this.start(url);
    }
  }

  get(url: string): Picture {
    return this.entries.get(url)?.picture ?? LOADING;
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  /** Another number after every picture that was read or failed. */
  readonly getVersion = (): number => this.version;

  private start(url: string): void {
    const image = new Image();
    const entry: Entry = { image, picture: LOADING };
    this.entries.set(url, entry);
    const settle = (picture: Picture) => {
      // Dropped, or dropped and wanted again: this answer is about the old one.
      if (this.entries.get(url) !== entry) return;
      entry.picture = picture;
      this.version += 1;
      this.listeners.forEach((listener) => listener());
    };
    image.src = url;
    image.decode().then(
      () =>
        settle({
          state: "ready",
          size: { width: image.naturalWidth, height: image.naturalHeight },
        }),
      () => settle({ state: "failed" })
    );
  }
}
