"use client";

import { useEffect, useState } from "react";

/** The current time, moving on every `everyMs`, so "10 minutes ago" stays true on an open page. */
export function useNow(everyMs: number = 60_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), everyMs);
    return () => clearInterval(timer);
  }, [everyMs]);
  return now;
}
