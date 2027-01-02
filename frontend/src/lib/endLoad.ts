const ended = new WeakMap<HTMLImageElement, string>();

/**
 * A `ref` for a large picture: when it leaves the page, its request ends. The browser would
 * read it to the end, and the next picture would wait behind one that nobody sees.
 */
export function endLoadOnLeave(image: HTMLImageElement | null): (() => void) | undefined {
  if (image === null) return undefined;
  // In development React takes every ref away once and gives it back.
  const before = ended.get(image);
  if (before) image.src = before; // none: it is not asked for yet
  return () => {
    ended.set(image, image.src);
    image.removeAttribute("src");
  };
}
