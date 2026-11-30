"use client";

import { useEffect, useState } from "react";

/**
 * Pixels of the layout viewport currently covered by the on-screen keyboard
 * (0 when there is none or `visualViewport` is unsupported). Lets a sticky or
 * fixed bottom bar sit above the keyboard. Only listens while `enabled`.
 */
export function useKeyboardOffset(enabled: boolean = true): number {
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    if (!enabled || typeof window === "undefined") return;
    const vv = window.visualViewport;
    if (!vv) return;
    const update = () => {
      setOffset(Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop)));
    };
    update();
    vv.addEventListener("resize", update);
    vv.addEventListener("scroll", update);
    return () => {
      vv.removeEventListener("resize", update);
      vv.removeEventListener("scroll", update);
      setOffset(0);
    };
  }, [enabled]);

  return offset;
}
