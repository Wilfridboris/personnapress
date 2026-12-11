"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Check, Loader2 } from "lucide-react";
import { useSaveTracker, type SaveTracker } from "@/lib/saveTracker";
import { cn } from "@/lib/utils";

/** "Saved" turns into "Saved at 10:42" after this long. */
export const SAVED_FADE_MS = 3_000;
/** "Saved" is announced at most once in this window; "Not saved" always is. */
export const SAVED_ANNOUNCE_GAP_MS = 10_000;

const CLOCK = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

export interface SaveStatusProps {
  /** Defaults to the page's tracker from `SaveTrackerProvider`. */
  tracker?: SaveTracker;
  className?: string;
}

/**
 * Kit 4.13 save status: nothing while idle, "Saving" while a save runs,
 * "Saved" (fading to "Saved at 10:42" after 3 s), and "Not saved. Retry"
 * when a save failed. Its own `role="status"` region announces "Saved" at
 * most once per 10 s and "Not saved" every time; use one per page.
 */
export function SaveStatus({ tracker: trackerProp, className }: SaveStatusProps) {
  const pageTracker = useSaveTracker();
  const tracker = trackerProp ?? pageTracker;
  const summary = useSyncExternalStore(tracker.subscribe, tracker.getSummary, tracker.getSummary);

  // "Saved" shows for 3 s after each save, then the time.
  const [fadedCount, setFadedCount] = useState(0);
  useEffect(() => {
    if (summary.status !== "saved" || summary.savedCount === 0) return;
    const count = summary.savedCount;
    const id = setTimeout(() => setFadedCount(count), SAVED_FADE_MS);
    return () => clearTimeout(id);
  }, [summary.status, summary.savedCount]);
  const showTime = fadedCount === summary.savedCount && summary.savedAt !== null;

  // The live region's text: "Saved" at most once per 10 s, "Not saved" always.
  // Each announcement gets a new node (keyed by `seq`), so the same words are
  // read again.
  const [announcement, setAnnouncement] = useState({ text: "", seq: 0 });
  const lastSavedAnnounce = useRef(0);
  const announcedCount = useRef(0);
  const announcedFails = useRef(0);
  useEffect(() => {
    let text: string | null = null;
    if (summary.failCount !== announcedFails.current) {
      // Every failed save, a failed Retry and a second field included.
      announcedFails.current = summary.failCount;
      text = "Not saved.";
    } else if (summary.status === "saved" && summary.savedCount !== announcedCount.current) {
      announcedCount.current = summary.savedCount;
      const now = Date.now();
      if (now - lastSavedAnnounce.current >= SAVED_ANNOUNCE_GAP_MS) {
        lastSavedAnnounce.current = now;
        text = "Saved.";
      }
    }
    if (text === null) return;
    const said = text;
    // Not cancelled by the next change: a failure followed at once by a
    // Retry is still read out.
    setTimeout(() => setAnnouncement((prev) => ({ text: said, seq: prev.seq + 1 })), 0);
  }, [summary.status, summary.savedCount, summary.failCount]);

  const [retrying, setRetrying] = useState(false);
  async function retry() {
    setRetrying(true);
    try {
      await tracker.retryFailed();
    } finally {
      setRetrying(false);
    }
  }

  let visible: React.ReactNode = null;
  if (summary.status === "saving") {
    visible = (
      <span data-save-status="saving" className="inline-flex items-center gap-1.5 text-ink">
        <Loader2 className="size-3.5 shrink-0 motion-safe:animate-spin" aria-hidden="true" />
        Saving
      </span>
    );
  } else if (summary.status === "saved" && summary.savedAt) {
    visible = (
      <span data-save-status="saved" className="inline-flex items-center gap-1.5 text-graphite">
        <Check className="size-3.5 shrink-0" aria-hidden="true" />
        {showTime ? `Saved at ${CLOCK.format(summary.savedAt)}` : "Saved"}
      </span>
    );
  } else if (summary.status === "error") {
    visible = (
      <span data-save-status="error" className="inline-flex items-center gap-1.5 text-danger">
        Not saved.
        <button
          type="button"
          onClick={() => void retry()}
          disabled={retrying}
          aria-busy={retrying || undefined}
          className="-my-2 inline-flex min-h-11 items-center px-1 font-medium text-danger underline underline-offset-4 hover:no-underline disabled:cursor-wait disabled:opacity-60 md:min-h-8"
        >
          Retry
        </button>
      </span>
    );
  }

  return (
    <span className={cn("inline-flex items-center text-[0.8125rem] leading-normal", className)}>
      {visible}
      <span role="status" className="sr-only">
        {announcement.text ? <span key={announcement.seq}>{announcement.text}</span> : null}
      </span>
    </span>
  );
}
