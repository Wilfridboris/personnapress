"use client";

import { useSyncExternalStore } from "react";

const noopSubscribe = () => () => {};

/**
 * False on the server and in the first client render, then true. For what the
 * server cannot know (the browser's time zone, data already in the cache), so
 * both renders match.
 */
export function useHydrated(): boolean {
  return useSyncExternalStore(noopSubscribe, () => true, () => false);
}
