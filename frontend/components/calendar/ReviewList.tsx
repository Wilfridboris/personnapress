"use client";

import { useId } from "react";
import { Card, CardLink } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { SkeletonGroup, SkeletonText } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { formatDashboardTime } from "@/components/dashboard/DashboardSummary";
import { calendarTitle } from "@/lib/calendarEntries";
import { campaignDisplayStatus } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import type { CampaignListItem } from "@/lib/types";

/**
 * The time a Campaign waiting for review is set to go out: the scheduled run
 * of its posts, or the Campaign's time for a blog-only one. Null when it has
 * none.
 */
function reviewTime(campaign: CampaignListItem): string | null {
  const posts = campaign.posts ?? [];
  const postTime = posts.find((p) => p.scheduled_at)?.scheduled_at ?? null;
  if (postTime) return postTime;
  return posts.length === 0 && campaign.status === "pending_approval" ? campaign.scheduled_at : null;
}

export interface ReviewListProps {
  campaigns: CampaignListItem[] | undefined;
  isLoading: boolean;
  isError: boolean;
  /** Only Campaigns with a post on this platform; null for all. */
  platform: string | null;
  /** Loads the list again after an error. */
  onRetry: () => void;
  /** The current time, from the page render. */
  now: Date;
}

/**
 * "Waiting for review" (s27): every Campaign in Needs review or Partly
 * published for the Client, each linking to its Campaign page.
 */
export function ReviewList({ campaigns, isLoading, isError, platform, onRetry, now }: ReviewListProps) {
  const headingId = useId();
  const items = (campaigns ?? []).filter(
    (c) => !platform || (c.posts ?? []).some((p) => p.platform === platform),
  );

  return (
    <section aria-labelledby={headingId} className="min-w-0">
      <h2 id={headingId} className="mb-3 font-display text-2xl font-bold leading-tight text-ink">
        Waiting for review
      </h2>
      {isLoading ? (
        <SkeletonGroup label="Waiting for review">
          <SkeletonText lines={4} />
        </SkeletonGroup>
      ) : isError ? (
        <InlineAlert tone="danger" action={{ children: "Try again", onClick: onRetry }}>
          Waiting for review did not load.
        </InlineAlert>
      ) : items.length === 0 ? (
        <EmptyState variant="inline" title="Nothing is waiting for review." />
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((campaign) => {
            const status = campaignDisplayStatus(campaign);
            const time = reviewTime(campaign);
            const when = formatDashboardTime(time);
            // Needs review with a time is held: it waits for approval. A Partly
            // published Campaign shows a time only while it is still ahead.
            const held = status.key === "needs_review";
            const showTime =
              !!when && (held || (time !== null && asUtcDate(time).getTime() > now.getTime()));
            return (
              <Card key={campaign.id} as="li" interactive padding="sm" className="flex flex-col gap-2">
                <CardLink href={`/campaigns/${campaign.id}`} className="font-body text-sm font-medium line-clamp-2 break-words">
                  {calendarTitle(campaign)}
                </CardLink>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <StatusBadge domain="campaign" status={status.key} detail={status.detail} />
                  {showTime && when && (
                    <p className="font-body text-xs text-graphite">
                      Scheduled <time dateTime={when.iso}>{when.text}</time>
                      {held ? ". Held until approved." : null}
                    </p>
                  )}
                </div>
              </Card>
            );
          })}
        </ul>
      )}
    </section>
  );
}
