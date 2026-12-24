import { describe, expect, it } from "vitest";

import { arrowTarget, commandFor, mayRepeat, type Key } from "./keys";

const key = (value: string, over: Partial<Key> & { numLock?: boolean } = {}): Key => ({
  key: value,
  code: "",
  shiftKey: false,
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  getModifierState: (name: string) => name === "NumLock" && over.numLock === true,
  ...over,
});

describe("commandFor", () => {
  it("reads the numbers from the place of the key, whatever Shift types there", () => {
    expect(commandFor(key("2", { code: "Digit2" }))).toEqual({ do: "toggle", number: 2 });
    expect(commandFor(key('"', { code: "Digit2", shiftKey: true }))).toEqual({
      do: "keep-only",
      number: 2,
    });
    expect(commandFor(key("0", { code: "Digit0" }))).toBeNull();
  });

  it("on the number pad, Shift + 1 arrives as End without Shift", () => {
    expect(commandFor(key("1", { code: "Numpad1" }))).toEqual({ do: "toggle", number: 1 });
    expect(commandFor(key("End", { code: "Numpad1", numLock: true }))).toEqual({
      do: "keep-only",
      number: 1,
    });
    // Num Lock off: the key really is End.
    expect(commandFor(key("End", { code: "Numpad1" }))).toBeNull();
  });

  it("Ctrl + Z is Undo; other combinations belong to the browser", () => {
    expect(commandFor(key("z", { ctrlKey: true }))).toEqual({ do: "undo" });
    for (const value of ["a", "n", "p", "u", "Enter", "-"]) {
      expect(commandFor(key(value, { ctrlKey: true }))).toBeNull();
    }
    expect(commandFor(key("ArrowLeft", { altKey: true }))).toBeNull();
  });

  it("Caps Lock does not turn a letter off, Shift does", () => {
    expect(commandFor(key("A"))).toEqual({ do: "keep-all" });
    expect(commandFor(key("A", { shiftKey: true }))).toBeNull();
    expect(commandFor(key("Enter", { shiftKey: true }))).toBeNull();
  });
});

it("only moving and zooming go on while the key is held", () => {
  const repeating = ["ArrowRight", "+", "Enter", "a", "u", "n", "p", "d"].filter((value) =>
    mayRepeat(commandFor(key(value))!)
  );
  expect(repeating).toEqual(["ArrowRight", "+"]);
});

describe("arrowTarget", () => {
  it("in one row every arrow is one step, and the ends hold", () => {
    const row = { count: 3, columns: 3, rows: 1 };
    expect(arrowTarget(0, "right", row)).toBe(1);
    expect(arrowTarget(1, "down", row)).toBe(2);
    expect(arrowTarget(2, "right", row)).toBe(2);
    expect(arrowTarget(0, "up", row)).toBe(0);
  });

  it("in two rows up and down change the row", () => {
    const square = { count: 4, columns: 2, rows: 2 };
    expect(arrowTarget(1, "down", square)).toBe(3);
    expect(arrowTarget(3, "up", square)).toBe(1);
    expect(arrowTarget(2, "down", square)).toBe(2);
  });
});
