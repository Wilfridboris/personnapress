"use client";

import { useId, type ReactNode } from "react";
import { ViewLiveLink } from "@/components/campaigns/ViewLiveLink";
import { Card } from "@/components/ui/Card";
import type { BestPost, ClientSummary, PostMetricItem } from "@/hooks/usePostMetrics";
import { fmt } from "@/lib/formatters";
import { counted, engagementTotal, isStoryOver } from "@/lib/postMetrics";
import { platformName } from "@/lib/publishReadiness";
import { cn } from "@/lib/utils";
import { SUMMARY_GRID } from "./AnalyticsSkeleton";
import { PostKind } from "./PostKind";
import { PostTitle } from "./PostTitle";

function SummaryCard({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return (
    <Card className={cn("flex min-w-0 flex-col gap-1 md:p-5", className)}>
      <p className="font-body text-label text-graphite">{label}</p>
      {children}
    </Card>
  );
}

function Headline({ children }: { children: ReactNode }) {
  return <p className="font-body text-2xl font-semibold text-ink">{children}</p>;
}

/** A small line under the headline, or in place of one: a total that no platform gave is not 0. */
function Detail({ children }: { children: ReactNode }) {
  return <p className="font-body text-xs leading-5 text-graphite text-pretty">{children}</p>;
}

function BestPostDetails({ best, listed, now }: { best: BestPost; listed?: PostMetricItem; now: number }) {
  const trial = best.trial ?? listed?.trial;
  const published_at = best.published_at ?? listed?.published_at;
  const isStory = best.post_format === "story";
  return (
    <>
      <PostKind post={{ ...best, trial }} />
      <PostTitle title={best.campaign_title} campaignId={best.campaign_id} className="text-base font-semibold" />
      <Detail>{counted(best.engagements, "engagement", "engagements")}</Detail>
      {isStoryOver({ post_format: best.post_format, published_at }, now) ? (
        <Detail>Ended</Detail>
      ) : (
        // A Story of unknown age may be over, and its link may lead nowhere.
        !(isStory && !published_at) && (
          <span className="font-body text-sm empty:hidden">
            <ViewLiveLink
              href={best.permalink}
              platformName={`${platformName(best.platform)}: ${best.campaign_title}`}
              className="md:inline-flex md:min-h-6 md:items-center"
            />
          </span>
        )
      )}
    </>
  );
}

interface Props {
  summary: ClientSummary;
  /** The posts of the list, for what an older API does not say about the best post. */
  posts?: PostMetricItem[];
  now: number;
}

export function MetricsSummaryCards({ summary, posts, now }: Props) {
  const headingId = useId();
  const { best_post: best, engagement_rate: rate, posts_with_impressions: counting, posts_total: all } = summary;
  const parts = [
    counted(summary.total_likes, "like", "likes"),
    counted(summary.total_comments, "comment", "comments"),
    counted(summary.total_shares, "share", "shares"),
  ].filter((part): part is string => part !== null);
  const engagements = engagementTotal(summary.total_engagements, [
    summary.total_likes,
    summary.total_comments,
    summary.total_shares,
  ]);

  return (
    <section aria-labelledby={headingId}>
      <h2 id={headingId} className="mb-4 font-display text-2xl font-bold leading-tight text-ink">
        All platforms
      </h2>
      <div className={SUMMARY_GRID}>
        <SummaryCard label="Best post" className="col-span-2">
          {best?.engagements ? (
            <BestPostDetails
              best={best}
              listed={posts?.find((post) => post.published_post_id === best.published_post_id)}
              now={now}
            />
          ) : (
            <Detail>No engagements yet</Detail>
          )}
        </SummaryCard>

        <SummaryCard label="Total impressions">
          {summary.total_impressions == null ? (
            <Detail>No numbers yet</Detail>
          ) : (
            <>
              <Headline>{fmt(summary.total_impressions)}</Headline>
              {counting !== undefined && all !== undefined && counting < all && (
                <Detail>
                  From {counting} of {all} posts
                </Detail>
              )}
            </>
          )}
        </SummaryCard>

        <SummaryCard label="Total engagements">
          {engagements !== null && <Headline>{fmt(engagements)}</Headline>}
          {parts.map((part) => (
            <Detail key={part}>{part}</Detail>
          ))}
          {engagements === null && parts.length === 0 && <Detail>No numbers yet</Detail>}
        </SummaryCard>

        <SummaryCard label="Engagement rate" className="max-lg:col-span-2">
          {rate == null ? (
            <Detail>No numbers yet</Detail>
          ) : (
            <>
              <Headline>{(rate * 100).toFixed(1)}%</Headline>
              <Detail>Engagements divided by impressions, for posts that have both.</Detail>
            </>
          )}
        </SummaryCard>
      </div>
    </section>
  );
}
