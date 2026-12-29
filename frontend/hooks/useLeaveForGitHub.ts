"use client";

import { useCallback, useEffect, useState } from "react";
import { leaveFor } from "@/lib/githubSignIn";

/**
 * Leave the page for GitHub. `leaving` stays true until the browser is gone, so
 * the button that was clicked stays busy and nothing else can be started.
 */
export function useLeaveForGitHub(): { leaving: boolean; leave: (url: string) => void } {
  const [leaving, setLeaving] = useState(false);

  // "Back" can bring this page out of the browser's memory exactly as it was left.
  useEffect(() => {
    const onPageShow = (e: PageTransitionEvent) => {
      if (e.persisted) setLeaving(false);
    };
    window.addEventListener("pageshow", onPageShow);
    return () => window.removeEventListener("pageshow", onPageShow);
  }, []);

  const leave = useCallback((url: string) => {
    setLeaving(true);
    leaveFor(url);
  }, []);

  return { leaving, leave };
}
