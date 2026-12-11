"use client";

import { RefreshCw } from "lucide-react";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MAX_PUBLISH_ATTEMPTS } from "@/hooks/usePublishRetry";

export interface PostFailureAlertProps {
  /** "Instagram". */
  platformName: string;
  /** The plain reason from the backend (`publish_error`). */
  message: string;
  /** How many times the publish job has run. */
  attemptCount: number;
  /** The Campaign takes a retry now (Failed or Partly published). */
  canRetry: boolean;
  /** Another publish of this Campaign is still running. */
  publishRunning?: boolean;
  /** This post's retry is running. */
  retrying?: boolean;
  /** The post was sent with no answer: the retry posts again anyway. */
  outcomeUnknown?: boolean;
  onRetry: (postAgainAnyway: boolean) => void;
}

/** True when a failed post can be retried now (below the attempt limit, no publish running). */
export function retryOffered(attemptCount: number, canRetry: boolean, publishRunning: boolean): boolean {
  return canRetry && !publishRunning && attemptCount < MAX_PUBLISH_ATTEMPTS;
}

/** "Attempt 1 of 3", the limit line, or the still-running line (s23). */
export function retryAttemptText(attemptCount: number, publishRunning: boolean): string {
  const attempt = Math.min(Math.max(attemptCount, 1), MAX_PUBLISH_ATTEMPTS);
  if (publishRunning) return "Publishing is still running. Refresh in a few minutes to see the result.";
  if (attemptCount >= MAX_PUBLISH_ATTEMPTS) {
    return `Attempt ${attempt} of ${MAX_PUBLISH_ATTEMPTS}. No retries are left for this publish.`;
  }
  return `Attempt ${attempt} of ${MAX_PUBLISH_ATTEMPTS}`;
}

/**
 * A failed post's alert at the top of its destination card (kit 6.3, s23):
 * the platform's reason, "Retry Instagram" and "Attempt 1 of 3". It replaces
 * the Retry panel under the posts.
 */
export function PostFailureAlert({
  platformName,
  message,
  attemptCount,
  canRetry,
  publishRunning = false,
  retrying = false,
  outcomeUnknown = false,
  onRetry,
}: PostFailureAlertProps) {
  const offersRetry = retryOffered(attemptCount, canRetry, publishRunning);
  return (
    <InlineAlert
      tone="danger"
      live={false}
      action={
        offersRetry
          ? {
              children: outcomeUnknown ? "Post again anyway" : `Retry ${platformName}`,
              "aria-label": outcomeUnknown
                ? `I checked ${platformName} and the post is not there. Post again anyway.`
                : undefined,
              iconStart: RefreshCw,
              loading: retrying,
              loadingLabel: `Retrying ${platformName}`,
              onClick: () => onRetry(outcomeUnknown),
            }
          : undefined
      }
    >
      <p>{message}</p>
      {canRetry ? (
        <p className="mt-1 text-[0.8125rem] text-graphite">
          {retryAttemptText(attemptCount, publishRunning)}
        </p>
      ) : null}
    </InlineAlert>
  );
}
