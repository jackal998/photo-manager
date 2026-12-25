// The panel with the keys of "Decide one by one": it opens by itself once, ever.
// The server's settings remember that, so another browser window knows it too.

import { create } from "zustand";

import { getSettings, patchSettings } from "@/api/client";

const SEEN = "ui.decide_view.keys_seen";

export interface DecideKeysPanel {
  /** "asking": the settings have not said yet whether this is the first time. */
  state: "unknown" | "asking" | "first" | "open" | "closed";
  /** The view has opened. */
  begin(): Promise<void>;
  show(): void;
  hide(): void;
}

export const useDecideKeysPanel = create<DecideKeysPanel>()((set, get) => ({
  state: "unknown",

  async begin() {
    if (get().state !== "unknown") {
      if (get().state === "open") set({ state: "closed" });
      return;
    }
    set({ state: "asking" });
    let seen = true;
    try {
      seen = (await getSettings())[SEEN] === true;
    } catch (err) {
      // Without the settings the view still works; "?" opens the panel.
      console.warn("The settings could not be read:", err);
    }
    // The user was quicker and opened it with "?".
    if (get().state === "asking") set({ state: seen ? "closed" : "first" });
  },

  show() {
    set({ state: "open" });
  },

  hide() {
    if (get().state === "first") {
      patchSettings({ [SEEN]: true }).catch((err: unknown) => {
        console.warn("The keys panel will open by itself once more:", err);
      });
    }
    set({ state: "closed" });
  },
}));

/** Keys that decide wait until the panel is out of the way. */
export const isKeysPanelClosed = () => useDecideKeysPanel.getState().state === "closed";
