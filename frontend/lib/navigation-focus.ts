// Moves focus to the page heading after a client-side navigation (Kit 4.5).
//
// AppShell marks each pathname change after the first render, with the
// pathname it was set for. The next PageHeader on that same pathname takes
// the mark and focuses its H1. A first page load never sets the mark, so
// focus is left alone there. A mark that no PageHeader takes (the Campaign
// page and onboarding have none) expires, and a mark for another pathname is
// never taken, so a later header cannot steal focus without a navigation.

type Listener = () => void;

/** How long a mark waits for a PageHeader to mount (a page that loads first). */
export const NAVIGATION_FOCUS_TTL_MS = 10_000;

export interface NavigationMark {
  pathname: string;
  at: number;
}

let pending: NavigationMark | null = null;
const listeners = new Set<Listener>();

/** Called by AppShell when the pathname changes after the first render. */
export function markClientNavigation(pathname: string): void {
  pending = { pathname, at: Date.now() };
  for (const listener of [...listeners]) listener();
}

function isExpired(mark: NavigationMark): boolean {
  return Date.now() - mark.at >= NAVIGATION_FOCUS_TTL_MS;
}

/**
 * Takes the mark for this pathname, once. The caller that gets a mark moves
 * focus; it gets null when there is none, it expired, or it is for another page.
 */
export function takeNavigationFocus(pathname: string): NavigationMark | null {
  const mark = pending;
  if (!mark) return null;
  if (isExpired(mark)) {
    pending = null;
    return null;
  }
  if (mark.pathname !== pathname) return null;
  pending = null;
  return mark;
}

/**
 * Hands a taken mark back, for a header that unmounts while its H1 still holds
 * the focus (a loading header replaced by the loaded one). The next PageHeader
 * on the same pathname takes it. A newer mark is never replaced.
 */
export function returnNavigationFocus(mark: NavigationMark): void {
  // No listeners are called: this runs while the old header unmounts, and the
  // replacing header takes the mark from its own mount effect.
  if (pending) return;
  pending = mark;
}

export function subscribeNavigation(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Test helper: forget any pending mark and listeners. */
export function resetNavigationFocus(): void {
  pending = null;
  listeners.clear();
}
