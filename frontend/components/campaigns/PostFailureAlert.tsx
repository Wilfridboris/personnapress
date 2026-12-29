"use client";

import { RefreshCw } from "lucide-react";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MAX_PUBLISH_ATTEMPTS } from "@/hooks/usePublishRetry";

export interface PostFailureAlertProps {
  /** "Instagram". */
  platformName: string;
  /** The plain reason from the backend (`publish_error`). */
  message: string;
  /** How many times the publish job has run; null when that is not known. */
  attemptCount: number | null;
  /** The Campaign takes a retry of this post now. */
  canRetry: boolean;
  /** Another publish of this Campaign is still running. */
  publishRunning?: boolean;
  /** This post's retry is running. */
  retrying?: boolean;
  onRetry: () => void;
}

/** True when a failed post can be retried now (below the attempt limit, no publish running). */
export function retryOffered(attemptCount: number, canRetry: boolean, publishRunning: boolean): boolean {
  return canRetry && !publishRunning && attemptCount < MAX_PUBLISH_ATTEMPTS;
}

/**
 * The server's reasons for a post that never left all say so: it was late for
 * its approval or by a day, or its account was not connected. The attempt
 * count belongs to the whole publish, so it cannot tell.
 */
function wasNeverSent(reason: string | undefined): boolean {
  return !!reason?.includes("was not sent");
}

/**
 * "Attempt 1 of 3", the limit line, or the still-running line (s23). Null for
 * a post that was never sent: nothing was attempted, so nothing is counted.
 */
export function retryAttemptText(attemptCount: number, publishRunning: boolean, reason?: string): string | null {
  if (publishRunning) return "Publishing is still running. Refresh in a few minutes to see the result.";
  const attempt = Math.min(Math.max(attemptCount, 1), MAX_PUBLISH_ATTEMPTS);
  const noneLeft = attemptCount >= MAX_PUBLISH_ATTEMPTS ? "No retries are left for this publish." : null;
  if (wasNeverSent(reason)) return noneLeft;
  if (noneLeft) return `Attempt ${attempt} of ${MAX_PUBLISH_ATTEMPTS}. ${noneLeft}`;
  return `Attempt ${attempt} of ${MAX_PUBLISH_ATTEMPTS}`;
}

/**
 * A failed post's alert at the top of its destination card (kit 6.3, s23):
 * the platform's reason, "Retry Instagram" and "Attempt 1 of 3" (no count for
 * a post that was never sent). It replaces
 * the Retry panel under the posts. A post sent with no answer is not a
 * failure: UnknownResultAlert asks about it.
 */
export function PostFailureAlert({
  platformName,
  message,
  attemptCount,
  canRetry,
  publishRunning = false,
  retrying = false,
  onRetry,
}: PostFailureAlertProps) {
  const offersRetry = retryOffered(attemptCount ?? 0, canRetry, publishRunning);
  const attemptText = canRetry && attemptCount !== null ? retryAttemptText(attemptCount, publishRunning, message) : null;
  return (
    <InlineAlert
      tone="danger"
      live={false}
      action={
        offersRetry
          ? {
              children: `Retry ${platformName}`,
              iconStart: RefreshCw,
              loading: retrying,
              loadingLabel: `Retrying ${platformName}`,
              onClick: onRetry,
            }
          : undefined
      }
    >
      <p>{message}</p>
      {attemptText ? <p className="mt-1 text-[0.8125rem] text-graphite">{attemptText}</p> : null}
    </InlineAlert>
  );
}
