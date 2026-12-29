"use client";

import { useId } from "react";
import { Card, CardLink } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { SkeletonGroup, SkeletonText } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { formatDashboardTime } from "@/components/dashboard/DashboardSummary";
import { calendarTitle } from "@/lib/calendarEntries";
import { listNames } from "@/lib/campaignRuns";
import { postChipStatus, postName } from "@/lib/contentList";
import { platformName, postHref, SOCIAL_PLATFORMS } from "@/lib/publishReadiness";
import { campaignBadgeStatus, campaignDisplayStatus } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import type { CampaignListItem } from "@/lib/types";

/**
 * When a Campaign waiting for review is set to go out: the earliest of the
 * scheduled run of its posts and its Blog's time, else the Campaign's own time
 * for one without posts. Null when it has none.
 */
export function reviewTime(campaign: CampaignListItem): string | null {
  const posts = campaign.posts ?? [];
  const times = [posts.find((p) => p.scheduled_at)?.scheduled_at, campaign.article_scheduled_at].filter(
    (t): t is string => !!t,
  );
  if (times.length > 0) {
    return times.reduce((first, t) => (asUtcDate(t).getTime() < asUtcDate(first).getTime() ? t : first));
  }
  return posts.length === 0 && campaign.status === "pending_approval" ? campaign.scheduled_at : null;
}

const HEADING = "Needs your attention";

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
 * "Needs your attention" (s27): every Campaign of the Client that waits for the
 * person: in Needs review, Partly published, Failed, with a post that may be
 * live, or with one that failed while the others still go out.
 */
export function ReviewList({ campaigns, isLoading, isError, platform, onRetry, now }: ReviewListProps) {
  const headingId = useId();
  const items = (campaigns ?? []).filter(
    (c) => !platform || (c.posts ?? []).some((p) => p.platform === platform),
  );

  return (
    <section aria-labelledby={headingId} className="min-w-0">
      <h2 id={headingId} className="mb-3 font-display text-2xl font-bold leading-tight text-ink">
        {HEADING}
      </h2>
      {isLoading ? (
        <SkeletonGroup label={HEADING}>
          <SkeletonText lines={4} />
        </SkeletonGroup>
      ) : isError ? (
        <InlineAlert tone="danger" action={{ children: "Try again", onClick: onRetry }}>
          These Campaigns did not load.
        </InlineAlert>
      ) : items.length === 0 ? (
        <EmptyState variant="inline" title="Nothing needs your attention." />
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((campaign) => {
            const status = campaignDisplayStatus(campaign);
            const time = reviewTime(campaign);
            const when = formatDashboardTime(time);
            // Needs review with a time is held: it waits for approval. A Partly
            // published Campaign shows a time only while it is still ahead.
            const held = status.key === "needs_review";
            const ahead = !!time && asUtcDate(time).getTime() > now.getTime();
            // The badge of a Scheduled Campaign carries its time already.
            const showTime = !!when && (held || (ahead && !status.detail));
            // Sent, with no answer: the entry leads to the question.
            const toCheck = (campaign.unknown_result_platforms ?? []).filter(
              (p) => !campaign.excluded_platforms?.includes(p),
            );
            // Of a Campaign that went out before, only the post itself may say that it failed.
            const failedPosts = held
              ? []
              : (campaign.posts ?? [])
                  .filter((p) =>
                    // In a Failed Campaign every chip reads Failed, also of a post that was never sent.
                    status.key === "failed" ? p.status === "failed" : postChipStatus(p, campaign, now) === "failed",
                  )
                  .map((p) => p.platform);
            const failed = [...new Set([...(campaign.failed_platforms ?? []), ...failedPosts])].filter(
              (p) => !campaign.excluded_platforms?.includes(p),
            );
            const failedNames = failed.map((platform) => {
              const post = campaign.posts?.find((p) => p.platform === platform);
              return post ? postName(post) : platformName(platform);
            });
            const about = [...toCheck, ...failed];
            const single = about.length === 1 && SOCIAL_PLATFORMS.has(about[0]) ? about[0] : null;
            return (
              <Card key={campaign.id} as="li" interactive padding="sm" className="flex flex-col gap-2">
                <CardLink
                  href={single ? postHref(campaign.id, single) : `/campaigns/${campaign.id}`}
                  className="font-body text-sm font-medium line-clamp-2 break-words">
                  {calendarTitle(campaign)}
                </CardLink>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <StatusBadge domain="campaign" status={campaignBadgeStatus(campaign).key} detail={status.detail} />
                  {showTime && when && (
                    <p className="font-body text-xs text-graphite">
                      {ahead ? "Scheduled" : "Was due"} <time dateTime={when.iso}>{when.text}</time>
                      {/* Approving after the time removes it, so nothing goes out by itself. */}
                      {held ? (ahead ? ". Held until approved." : ". It needs a new time.") : null}
                    </p>
                  )}
                </div>
                {failed.length > 0 && (
                  <p className="font-body text-xs text-danger">{`${listNames(failedNames)} failed`}</p>
                )}
                {toCheck.length > 0 && (
                  <p className="font-body text-xs text-ink">
                    {toCheck.length === 1
                      ? `The ${platformName(toCheck[0])} post may be live. Check it.`
                      : `These posts may be live: ${toCheck.map(platformName).join(", ")}. Check each one.`}
                  </p>
                )}
              </Card>
            );
          })}
        </ul>
      )}
    </section>
  );
}
