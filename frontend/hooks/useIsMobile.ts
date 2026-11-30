"use client";

import { useSyncExternalStore } from "react";

/** Matches Tailwind's `max-md:` range (below the 768px `md` breakpoint). */
export const MOBILE_MEDIA_QUERY = "(max-width: 767.98px)";

function hasMatchMedia(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function";
}

function subscribe(onChange: () => void): () => void {
  if (!hasMatchMedia()) return () => {};
  const mq = window.matchMedia(MOBILE_MEDIA_QUERY);
  if (typeof mq.addEventListener === "function") {
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }
  // Safari < 14 only supports the deprecated listener API.
  mq.addListener(onChange);
  return () => mq.removeListener(onChange);
}

function getSnapshot(): boolean {
  return hasMatchMedia() && window.matchMedia(MOBILE_MEDIA_QUERY).matches;
}

export function getServerSnapshot(): boolean {
  return false;
}

/** True below the `md` breakpoint. Always false during SSR and hydration. */
export function useIsMobile(): boolean {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}
