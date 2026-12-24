"use client";

import { useEffect, useRef } from "react";

const MARK = "ppLeaveGuard";

const onGuardEntry = () => Boolean(window.history.state?.[MARK]);

// Going back is asynchronous, so it waits for a guard that starts right after
// this one ends (the next dialog, or Strict Mode's second run).
let pendingBack: ReturnType<typeof setTimeout> | null = null;

/**
 * While `active`: the browser asks before a reload or a closed tab, and Back
 * runs `onBack` in place of leaving. Next.js has no way to block Back, so a
 * second history entry for the same page takes the first press. A jump over
 * several entries (a long press on Back) is not held.
 */
export function useLeaveGuard(active: boolean, onBack?: () => void): void {
  const onBackRef = useRef(onBack);
  useEffect(() => {
    onBackRef.current = onBack;
  });

  useEffect(() => {
    if (!active) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [active]);

  useEffect(() => {
    if (!active) return;
    if (pendingBack) {
      clearTimeout(pendingBack);
      pendingBack = null;
    }
    const href = window.location.href;
    const arm = () => {
      if (onGuardEntry()) return;
      // Next's own state goes along, so its router sees the same page.
      window.history.pushState({ ...window.history.state, [MARK]: true }, "", href);
    };
    const onPopState = () => {
      if (window.location.href !== href) return;
      arm();
      onBackRef.current?.();
    };
    arm();
    window.addEventListener("popstate", onPopState);
    return () => {
      window.removeEventListener("popstate", onPopState);
      pendingBack = setTimeout(() => {
        pendingBack = null;
        if (onGuardEntry()) window.history.back();
      }, 0);
    };
  }, [active]);
}
