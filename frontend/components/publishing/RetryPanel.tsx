"use client";

import { useState } from "react";
import { campaignsApi, jobsApi, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { HARD_LIMITS } from "@/lib/platformLimits";
import type { Campaign } from "@/lib/types";
import { statusLabel } from "@/lib/status";

interface RetryPanelProps {
  campaign: Campaign;
  /** A publish of this campaign is still running: no retry may start a second one. */
  publishRunning?: boolean;
  jobId: string;
  jobErrorDetails: Record<string, string> | null;
  attemptCount: number;
  onRetrySuccess: () => void;
  /**
   * Called when a retry has started and every 10 s while it runs (Story
   * 29.11), so the caller can refresh the leg states (the video status line).
   */
  onRetryActive?: () => void;
  /** Platforms removed from the Campaign (s20): no result or Retry is shown for them. */
  excludedPlatforms?: readonly string[];
}

const MAX_RETRIES = 3;
const SYNTHETIC_KEYS = new Set(["general", "error"]);

const PLATFORM_LABELS: Record<string, string> = {
  wordpress: "WordPress",
  "wordpress-com": "WordPress.com",
  webflow: "Webflow",
  x: "X",
  linkedin: "LinkedIn",
  github_pages: "GitHub Pages",
  instagram: "Instagram",
  facebook_page: "Facebook",
  threads: "Threads",
};

// Engine result tokens (backend publish_dispatch): the post may already be
// live, or another publish of the same post is still running.
const OUTCOME_UNKNOWN = "outcome_unknown";
const ALREADY_PUBLISHING = "already_publishing";
const INTERRUPTED = "interrupted";

function getErrorCopy(platform: string, error: string): string {
  const label = PLATFORM_LABELS[platform] ?? platform;
  if (error === OUTCOME_UNKNOWN) {
    return `PersonnaPress sent this post to ${label} but did not get an answer, so it may already be live. Check your ${label} account first. If the post is not there, choose Post again anyway.`;
  }
  if (error === INTERRUPTED) {
    return `Publishing to ${label} stopped part way. Posts that went out stay as they are; Retry ${label} sends only the rest.`;
  }
  if (error === ALREADY_PUBLISHING) {
    return `This post is already being published to ${label}. Wait a few minutes, then refresh to see the result.`;
  }
  if (error === "over_limit") {
    const limit = HARD_LIMITS[platform];
    if (limit !== undefined) {
      return `Your ${label} post is over the ${limit} character limit. Shorten it and retry.`;
    }
    return `Your ${label} post is over the character limit. Shorten it and retry.`;
  }
  return error;
}

export function RetryPanel({
  campaign,
  jobId,
  jobErrorDetails,
  attemptCount,
  onRetrySuccess,
  onRetryActive,
  publishRunning = false,
  excludedPlatforms = [],
}: RetryPanelProps) {
  const addToast = useUIStore((s) => s.addToast);
  const [isRetrying, setIsRetrying] = useState<Record<string, boolean>>({});

  if (!jobErrorDetails) return null;

  const platforms = Object.entries(jobErrorDetails)
    .filter(([platform]) => !excludedPlatforms.includes(platform))
    .map(([platform, result]) => ({
      platform,
      error: result,
      isSuccess: result === "success" || result === "success_text_only" || result === "already_published",
    }));

  // A partial publish is one where at least one real platform succeeded while
  // another did not; the header reflects that instead of a blanket failure.
  const realPlatforms = platforms.filter((p) => !SYNTHETIC_KEYS.has(p.platform));
  const isPartialPublish =
    realPlatforms.some((p) => p.isSuccess) && realPlatforms.some((p) => !p.isSuccess);
  const headerLabel = isPartialPublish ? statusLabel("campaign", "partly_published") : "Publishing failed";

  async function handleRetry(platform: string, postAgainAnyway = false) {
    setIsRetrying((prev) => ({ ...prev, [platform]: true }));
    try {
      const { job_id } = postAgainAnyway
        ? await campaignsApi.retryPublish(campaign.id, platform, { postAgainAnyway: true })
        : await campaignsApi.retryPublish(campaign.id, platform);
      onRetryActive?.();
      let ticks = 0;
      // Poll until terminal state
      await new Promise<void>((resolve, reject) => {
        const interval = setInterval(async () => {
          try {
            const job = await jobsApi.get(job_id);
            if (job.status === "complete" || job.status === "failed") {
              clearInterval(interval);
              resolve();
            } else if (++ticks % 5 === 0) {
              onRetryActive?.();
            }
          } catch (err) {
            clearInterval(interval);
            reject(err);
          }
        }, 2000);
      });
      onRetrySuccess();
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "Retry failed.", "error");
    } finally {
      setIsRetrying((prev) => ({ ...prev, [platform]: false }));
    }
  }

  return (
    <div className="border border-border p-4 space-y-3 mt-8">
      <h2 className="text-sm font-medium text-ink">
        {headerLabel}
      </h2>
      {platforms.map(({ platform, error, isSuccess }) => (
        <div
          key={platform}
          className="flex items-center justify-between py-2 border-b border-border last:border-0"
        >
          <div>
            {SYNTHETIC_KEYS.has(platform) ? (
              <p className="text-sm font-medium text-ink">Publishing error</p>
            ) : (
              <div className="flex items-center gap-2">
                <PlatformIcon platform={platform} className="size-3.5 text-graphite shrink-0" color="mono" />
                <p className="text-sm font-medium text-ink">{PLATFORM_LABELS[platform] ?? platform}</p>
              </div>
            )}
            {isSuccess ? (
              <p className="text-xs text-[#2E4F2E]">Published</p>
            ) : (
              <p className="text-xs text-[#8B0000]">{getErrorCopy(platform, error)}</p>
            )}
          </div>
          {!isSuccess && !SYNTHETIC_KEYS.has(platform) && publishRunning && (
            <p className="mt-2 text-sm text-graphite">Publishing is still running. Refresh in a few minutes to see the result.</p>
          )}
          {!isSuccess && !SYNTHETIC_KEYS.has(platform) && !publishRunning && (
            <div className="flex items-center gap-3">
              <span className="text-xs text-graphite">
                Attempt {attemptCount} of {MAX_RETRIES}
              </span>
              {attemptCount >= MAX_RETRIES ? (
                <span className="text-xs text-graphite">
                  Maximum retries reached. Reconnect {platform} and try again.
                </span>
              ) : error === OUTCOME_UNKNOWN ? (
                <button
                  type="button"
                  onClick={() => handleRetry(platform, true)}
                  disabled={isRetrying[platform]}
                  data-testid={`post-again-anyway-${platform}`}
                  aria-label={`I checked ${PLATFORM_LABELS[platform] ?? platform} and the post is not there. Post again anyway.`}
                  className="inline-flex items-center justify-center min-h-[44px] px-3 py-1.5 border border-[#8B0000] text-[#8B0000] text-xs font-medium hover:bg-[#8B0000] hover:text-white transition-colors rounded-none disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                >
                  {isRetrying[platform] ? (
                    <span
                      className="inline-block size-3 border-2 border-[#8B0000] border-t-transparent rounded-full animate-spin"
                      aria-hidden="true"
                    />
                  ) : (
                    "Post again anyway"
                  )}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => handleRetry(platform)}
                  disabled={isRetrying[platform]}
                  aria-label={`Retry publishing to ${PLATFORM_LABELS[platform] ?? platform}`}
                  className="inline-flex items-center justify-center min-h-[44px] px-3 py-1.5 border border-ink text-ink text-xs font-medium hover:bg-ink hover:text-white transition-colors rounded-none disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                >
                  {isRetrying[platform] ? (
                    <span
                      className="inline-block size-3 border-2 border-ink border-t-transparent rounded-full animate-spin"
                      aria-hidden="true"
                    />
                  ) : (
                    "Retry"
                  )}
                </button>
              )}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
