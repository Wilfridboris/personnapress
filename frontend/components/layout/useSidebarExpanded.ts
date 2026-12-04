"use client";

import { useSyncExternalStore } from "react";

/** Tailwind's `lg` breakpoint: the sidebar shows its text labels from here up. */
export const SIDEBAR_EXPANDED_QUERY = "(min-width: 1024px)";

function hasMatchMedia(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function";
}

function subscribe(onChange: () => void): () => void {
  if (!hasMatchMedia()) return () => {};
  const mq = window.matchMedia(SIDEBAR_EXPANDED_QUERY);
  if (typeof mq.addEventListener === "function") {
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }
  mq.addListener(onChange);
  return () => mq.removeListener(onChange);
}

function getSnapshot(): boolean {
  return hasMatchMedia() && window.matchMedia(SIDEBAR_EXPANDED_QUERY).matches;
}

function getServerSnapshot(): boolean {
  return false;
}

/**
 * True from lg up, where sidebar labels are visible and the collapsed label
 * tooltips are not mounted. False during SSR and hydration.
 */
export function useSidebarExpanded(): boolean {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}
