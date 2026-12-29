"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { campaignsApi, jobsApi, APIError } from "@/lib/api";
import { OUTCOME_UNKNOWN, parseJobResults } from "@/lib/publishJob";
import { platformName, postToastKey } from "@/lib/publishReadiness";
import { useUIStore } from "@/lib/stores/useUIStore";

/** The backend refuses a retry once the publish job has run this many times. */
export const MAX_PUBLISH_ATTEMPTS = 3;

const POLL_MS = 2000;
/** Every fifth poll (10 s) the caller refreshes the post states (Story 29.11). */
const ACTIVE_EVERY = 5;
/** About 5 minutes of polls; then the card unlocks and asks for a refresh. */
export const MAX_RETRY_POLLS = 150;
export const RETRY_UNCONFIRMED = "We could not confirm the retry. Refresh to see the result.";

/** The retry job did not end within MAX_RETRY_POLLS polls. */
class RetryUnconfirmedError extends Error {
  constructor() {
    super(RETRY_UNCONFIRMED);
  }
}

export interface PublishRetryOptions {
  campaignId: string;
  /** A retry started, and every 10 s while it runs: refresh the post states. */
  onActive?: () => void;
  /** A retry ended (complete or failed): refresh the page's data. */
  onSettled?: () => void;
}

export interface PublishRetry {
  /** Platforms whose retry is running now. */
  retrying: Readonly<Record<string, boolean>>;
  /**
   * Retries one platform's failed post and waits for its job to end.
   * `postAgainAnyway` confirms a retry after an unknown outcome.
   */
  retry: (platform: string, postAgainAnyway?: boolean) => Promise<void>;
}

/**
 * The retry of one failed post (s23), used by its destination card. It was
 * the Retry panel's logic: start the retry, poll its job every 2 s until it
 * ends, refresh the post states while it runs and the page once it ends. A
 * refused retry (for example the third attempt) shows the server's message.
 */
export function usePublishRetry({ campaignId, onActive, onSettled }: PublishRetryOptions): PublishRetry {
  const addToast = useUIStore((s) => s.addToast);
  const settleToasts = useUIStore((s) => s.settleToasts);
  const [retrying, setRetrying] = useState<Record<string, boolean>>({});
  // Polls still running, stopped when the page goes away.
  const timers = useRef(new Set<ReturnType<typeof setInterval>>());
  const callbacks = useRef({ onActive, onSettled });
  useEffect(() => {
    callbacks.current = { onActive, onSettled };
  });
  useEffect(() => {
    const running = timers.current;
    return () => {
      for (const timer of running) clearInterval(timer);
      running.clear();
    };
  }, []);

  const retry = useCallback(
    async (platform: string, postAgainAnyway = false) => {
      const about = [postToastKey(campaignId, platform)];
      setRetrying((prev) => ({ ...prev, [platform]: true }));
      try {
        const { job_id } = postAgainAnyway
          ? await campaignsApi.retryPublish(campaignId, platform, { postAgainAnyway: true })
          : await campaignsApi.retryPublish(campaignId, platform);
        settleToasts(about);
        callbacks.current.onActive?.();
        const results = await new Promise<Record<string, string>>((resolve, reject) => {
          let ticks = 0;
          const timer = setInterval(async () => {
            try {
              const job = await jobsApi.get(job_id);
              if (job.status === "complete" || job.status === "failed") {
                clearInterval(timer);
                timers.current.delete(timer);
                resolve(parseJobResults(job.error_details));
              } else if (++ticks >= MAX_RETRY_POLLS) {
                clearInterval(timer);
                timers.current.delete(timer);
                reject(new RetryUnconfirmedError());
              } else if (ticks % ACTIVE_EVERY === 0) {
                callbacks.current.onActive?.();
              }
            } catch (err) {
              clearInterval(timer);
              timers.current.delete(timer);
              reject(err);
            }
          }, POLL_MS);
          timers.current.add(timer);
        });
        callbacks.current.onSettled?.();
        // The card asks the same question as before: without a word it looks as if nothing was sent.
        if (results[platform] === OUTCOME_UNKNOWN) {
          const name = platformName(platform);
          addToast(
            `PersonPress tried again ${postAgainAnyway ? "and still" : "but"} got no answer from ${name}. ` +
              `The post may be live. Check ${name} before you answer.`,
            "error",
            { about },
          );
        }
      } catch (err) {
        if (err instanceof RetryUnconfirmedError) {
          // The job may still finish: refresh what the page shows, then ask for a refresh.
          callbacks.current.onSettled?.();
          addToast(RETRY_UNCONFIRMED, "error", { about });
        } else {
          addToast(err instanceof APIError ? err.message : "Retry failed.", "error", { about });
        }
      } finally {
        setRetrying((prev) => ({ ...prev, [platform]: false }));
      }
    },
    [campaignId, addToast, settleToasts],
  );

  return { retrying, retry };
}
