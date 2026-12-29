"use client";

import { useEffect, useState } from "react";
import { LATE_AFTER_MS } from "@/lib/articleSchedule";
import { asUtcDate } from "@/lib/utcDate";

/** A longer wait overflows a browser timer; look again after this long. */
const MAX_WAIT_MS = 60 * 60_000;

/**
 * The current time for a page that says something about these server times. It
 * moves on when one of them is reached, and once more when that one is late,
 * so what an open page says never stands on a time that has passed.
 */
export function useNowForTimes(times: (string | null | undefined)[]): number {
  const [now, setNow] = useState(() => Date.now());
  const next = times
    .flatMap((iso) => {
      const at = iso ? asUtcDate(iso).getTime() : NaN;
      return [at, at + LATE_AFTER_MS + 1];
    })
    .filter((at) => at > now)
    .reduce((first, at) => Math.min(first, at), Infinity);
  useEffect(() => {
    if (next === Infinity) return;
    // A little after it, so a timer that fires early never finds it still ahead.
    const wait = Math.max(0, Math.min(next - Date.now() + 50, MAX_WAIT_MS));
    const timer = setTimeout(() => setNow(Date.now()), wait);
    return () => clearTimeout(timer);
  }, [next, now]);
  return now;
}
