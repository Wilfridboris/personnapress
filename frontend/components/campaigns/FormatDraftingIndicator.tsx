"use client";

import { useEffect, useRef, useState } from "react";
import { TypewriterAnimation } from "@/components/campaigns/TypewriterAnimation";
import { useJobStatus, isJobTerminal } from "@/hooks/useJobStatus";
import type { PostFormat } from "@/lib/types";

const DRAFT_MESSAGES: Record<"thread" | "poll" | "document", string[]> = {
  document: [
    "Drafting your slides...",
    "Writing each slide in your voice...",
    "Laying out the PDF...",
  ],
  thread: [
    "Drafting your thread...",
    "Shaping each post in your voice...",
    "Ordering the thread for flow...",
  ],
  poll: [
    "Drafting your poll...",
    "Writing poll options in your voice...",
    "Setting a sensible poll duration...",
  ],
};

interface FormatDraftingIndicatorProps {
  jobId: string;
  format: Extract<PostFormat, "thread" | "poll" | "document">;
  /** Called once when the draft job reaches a terminal state (so the parent can refetch). */
  onComplete?: () => void;
  /** Called when the draft job fails, with a plain-language message. */
  onError?: (message: string) => void;
}

/**
 * Drafting state for a thread or poll leg (Story 27.7).
 *
 * Polls the format_generation job via useJobStatus and renders a format-aware
 * TypewriterAnimation (which already carries aria-live polite and a
 * prefers-reduced-motion pulse fallback). On completion it notifies the parent
 * to refetch the drafted content; on failure it surfaces a plain inline error
 * with no raw API codes.
 */
export function FormatDraftingIndicator({
  jobId,
  format,
  onComplete,
  onError,
}: FormatDraftingIndicatorProps) {
  const { job, error } = useJobStatus(jobId);
  const [messageIndex, setMessageIndex] = useState(0);
  const notifiedRef = useRef(false);

  const messages = DRAFT_MESSAGES[format];
  // A LinkedIn Document (Story 28.9) is retried from its own panel.
  const failureMessage =
    format === "document"
      ? "Creating the document did not finish. Use Try again to create it."
      : "Drafting did not finish. Please choose the format again to retry.";
  const failed = (isJobTerminal(job) && job?.status === "failed") || !!error;

  // Notify the parent exactly once when the job settles. A ref guard keeps this
  // a one-shot side effect without triggering an extra render. A polling error
  // (for example an expired session) counts as settled so the indicator never
  // spins forever waiting on a job that will never resolve.
  useEffect(() => {
    if (notifiedRef.current) return;
    if (!isJobTerminal(job) && !error) return;
    notifiedRef.current = true;
    if (job?.status === "failed" || error) {
      onError?.(failureMessage);
    } else {
      onComplete?.();
    }
  }, [job, error, onComplete, onError, failureMessage]);

  if (failed) {
    return (
      <p role="alert" className="text-sm text-danger py-2">
        {failureMessage}
      </p>
    );
  }

  return (
    <TypewriterAnimation
      statusMessages={messages}
      currentMessageIndex={messageIndex}
      onMessageComplete={() =>
        setMessageIndex((i) => (i + 1) % messages.length)
      }
    />
  );
}
