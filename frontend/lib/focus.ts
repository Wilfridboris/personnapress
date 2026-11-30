/** Elements that can take keyboard focus inside a dialog, drawer or sheet. */
export const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [contenteditable]:not([contenteditable="false"]), [tabindex]:not([tabindex="-1"])';

/**
 * Focusable descendants of `container` in DOM order, skipping anything that is
 * hidden, inert, aria-hidden, or not displayed at the current breakpoint (for
 * example a `md:hidden` close button on desktop). Shared by every focus trap so
 * they agree on what Tab can reach.
 */
export function getFocusableElements(
  container: HTMLElement,
  selector: string = FOCUSABLE_SELECTOR
): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(selector)).filter(
    (el) =>
      !el.closest('[hidden], [inert], [aria-hidden="true"]') &&
      window.getComputedStyle(el).display !== "none"
  );
}

/**
 * Keeps Tab and Shift+Tab cycling inside `container`. Returns true when it
 * moved focus (and prevented the default), so callers can chain handlers.
 */
export function trapTabKey(e: KeyboardEvent, container: HTMLElement): boolean {
  if (e.key !== "Tab") return false;
  const focusable = getFocusableElements(container);
  if (focusable.length === 0) return false;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  const active = document.activeElement;
  if (e.shiftKey) {
    if (active === first || !container.contains(active)) {
      e.preventDefault();
      last.focus();
      return true;
    }
  } else if (active === last || !container.contains(active)) {
    e.preventDefault();
    first.focus();
    return true;
  }
  return false;
}
