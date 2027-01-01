// The library, and whether its screen is the one that is shown.

import { create } from "zustand";

import * as api from "@/api/library";
import type { SmallPictures } from "@/api/library";
import { photosOf, type Photo } from "@/lib/library/layout";

interface LibraryState {
  /** Null while nobody knows yet whether there are photos to show. */
  isShown: boolean | null;
  /** Null until they are read. */
  photos: readonly Photo[] | null;
  /** The number of changes of the library: another one, and there is something new to show. */
  changes: number;
  /** There are photos to show. */
  hasPhotos: boolean;
  small: SmallPictures | null;
  /** A drive with photos cannot be reached. */
  isAway: boolean;

  /** The app starts: with photos this screen is the first one. */
  open(): Promise<void>;
  /** Is there something new? */
  look(): Promise<void>;
  /** Can the drives be reached? */
  askDrives(): Promise<void>;
  pause(isPaused: boolean): Promise<void>;
  show(isShown: boolean): void;
}

/** Another screen was asked for by its address: /?all or /?simple. */
const isOtherAsked = (): boolean => {
  const asked = new URLSearchParams(window.location.search);
  return asked.has("all") || asked.has("simple");
};

export const useLibrary = create<LibraryState>()((set, get) => {
  async function read(): Promise<void> {
    const answer = await api.getPhotos();
    set({ photos: photosOf(answer), changes: answer.changes });
  }

  return {
    isShown: isOtherAsked() ? false : null,
    photos: null,
    changes: 0,
    hasPhotos: false,
    small: null,
    isAway: false,

    async open() {
      try {
        await (get().isShown === null ? read() : get().look());
      } catch {
        // Then the other screens are there as ever.
      }
      if (get().isShown === null) set({ isShown: (get().photos?.length ?? 0) > 0 });
    },

    async look() {
      try {
        const { changes, photos: count, small } = await api.getState();
        set({ small, hasPhotos: count > 0 });
        const { isShown, photos } = get();
        if (!isShown) set({ changes });
        else if (photos === null || changes !== get().changes) await read();
      } catch {
        // The next look will tell.
      }
    },

    async askDrives() {
      const { away } = await api.getAway().catch(() => ({ away: get().isAway }));
      set({ isAway: away });
    },

    async pause(isPaused) {
      const answer = await api.pauseSmall(isPaused).catch(() => null);
      if (answer !== null) set({ small: answer.small });
    },

    show(isShown) {
      set({ isShown });
      // Loaded again, the page opens where the user was.
      window.history.replaceState(null, "", isShown ? "/" : "/?simple");
      // What came in while the other screen was shown.
      if (isShown) void read().catch(() => undefined);
    },
  };
});
