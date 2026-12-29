/** How long a page that is still loading may push the section away. */
const SETTLE_MS = 3000;
/** The person takes over: never pull them back. */
const TAKES_OVER = ["wheel", "touchstart", "pointerdown", "keydown"] as const;

/**
 * Brings a section to the top and keeps it there while media above it loads
 * and pushes it down, until the page is settled or the person does anything.
 * Returns how to stop.
 */
export function scrollToSettled(section: HTMLElement): () => void {
  const go = () => section.scrollIntoView({ block: "start" });
  go();
  if (typeof ResizeObserver === "undefined") return () => {};
  const observer = new ResizeObserver(go);
  const stop = () => {
    observer.disconnect();
    clearTimeout(timer);
    for (const type of TAKES_OVER) window.removeEventListener(type, stop);
  };
  const timer = setTimeout(stop, SETTLE_MS);
  for (const type of TAKES_OVER) window.addEventListener(type, stop, { passive: true });
  observer.observe(document.body);
  return stop;
}
