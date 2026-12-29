"use client";

import Link from "next/link";
import { ExternalLink, FileText } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardLink } from "@/components/ui/Card";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { RevoiceButton } from "@/components/campaigns/RevoiceButton";
import { safePermalink } from "@/components/dashboard/DashboardSummary";
import { campaignListTitle } from "@/lib/campaignTitle";
import { postChipLabel, postChipStatus, rowTimes, shownPosts, sourceLabel } from "@/lib/contentList";
import { platformName, postHref, SOCIAL_PLATFORMS } from "@/lib/publishReadiness";
import { campaignBadgeStatus } from "@/lib/status";
import { cn } from "@/lib/utils";
import type { CampaignListItem, CampaignListPost } from "@/lib/types";

// Controls inside an interactive Card sit above its stretched title link (kit 4.6).
const RAISED = "relative z-10";

const META = "font-body text-xs text-graphite";

const INLINE_LINK =
  "inline-flex min-h-11 items-center gap-1.5 font-body text-sm font-medium text-ink underline underline-offset-4 hover:text-graphite md:min-h-8";

function RowThumb({ campaign }: { campaign: CampaignListItem }) {
  const thumb = campaign.thumbnail;
  if (thumb?.kind === "image" && thumb.url) {
    return <MediaThumb kind="image" src={thumb.url} alt={thumb.alt} index={1} total={1} labelled size="sm" />;
  }
  if (thumb?.kind === "video") {
    return (
      <MediaThumb
        kind="video"
        alt={thumb.alt}
        index={1}
        total={1}
        labelled
        size="sm"
        durationSeconds={thumb.duration_seconds}
      />
    );
  }
  // No media: a quiet paper tile, so every row keeps the same left edge.
  return (
    <div
      aria-hidden="true"
      data-thumb-placeholder=""
      className="flex size-12 shrink-0 items-center justify-center rounded-none border border-border bg-paper-deep text-graphite"
    >
      <FileText className="size-4" />
    </div>
  );
}

function PostChip({ post, campaign }: { post: CampaignListPost; campaign: CampaignListItem }) {
  const key = postChipStatus(post, campaign);
  return (
    <li
      data-post-chip={key}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-none border px-2 py-0.5 font-body text-xs",
        key === "failed"
          ? "border-danger bg-white text-danger"
          : key === "may_be_live"
            ? "border-ink bg-highlighter text-ink"
            : "border-border bg-white text-ink",
      )}
    >
      <PlatformIcon platform={post.platform} className="size-3.5 shrink-0" />
      {postChipLabel(post, campaign)}
    </li>
  );
}

/** One Content row (s26): a kit Card opened through its title. */
export function CampaignRow({ campaign }: { campaign: CampaignListItem }) {
  const href = `/campaigns/${campaign.id}`;
  const title = campaign.title?.trim() || campaignListTitle(campaign);
  const display = campaignBadgeStatus(campaign);
  const times = rowTimes(campaign);
  const posts = shownPosts(campaign);
  const live = posts
    .map((post) => ({ post, url: post.status === "published" ? safePermalink(post.permalink) : undefined }))
    .filter((entry): entry is { post: CampaignListPost; url: string } => !!entry.url);
  const planHref = campaign.source === "plan" && campaign.roadmap_id ? `/roadmap/${campaign.roadmap_id}/review` : null;
  const canRevoice = campaign.status === "approved" || campaign.status === "published";
  // Each post that may be live leads to its own question on the Campaign page.
  const toCheck = (campaign.unknown_result_platforms ?? []).filter(
    (p) => SOCIAL_PLATFORMS.has(p) && !campaign.excluded_platforms?.includes(p),
  );
  // Anything else that went wrong has no link of its own: a failed post, or a blog destination.
  const hasFailedPost = posts.some((post) => postChipStatus(post, campaign) === "failed");
  const wentWrong =
    (["failed", "partly_published", "may_be_live"].includes(display.key) && (toCheck.length === 0 || hasFailedPost)) ||
    // One failed while the others still wait for their time.
    (display.key === "scheduled" && hasFailedPost);
  const hasActions = live.length > 0 || canRevoice || toCheck.length > 0 || wentWrong;

  return (
    <Card as="li" interactive padding="md" data-campaign-row={campaign.id} className="flex gap-4">
      <RowThumb campaign={campaign} />

      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
          {/* The title link comes first in the row, so Tab reaches it before any raised control. */}
          <h2 className="min-w-0 font-body text-base font-semibold leading-snug break-words">
            <CardLink href={href} className="line-clamp-2">
              {title}
            </CardLink>
          </h2>
          <StatusBadge domain="campaign" status={display.key} className="self-start shrink-0" />
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          {planHref ? (
            <Link
              href={planHref}
              className={cn(RAISED, "inline-flex min-h-11 items-center font-body text-xs text-graphite underline underline-offset-4 hover:text-ink md:min-h-6")}
            >
              Plan My Week<span className="sr-only">: open the week plan</span>
            </Link>
          ) : (
            <p className={META}>{sourceLabel(campaign.source)}</p>
          )}
          {times.map((time) => (
            <p key={time.prefix} className={META}>
              {time.prefix} {time.what ? `${time.what}, ` : ""}
              <time dateTime={time.iso}>{time.text}</time>
            </p>
          ))}
        </div>

        {posts.length > 0 && (
          <ul aria-label="Posts" className="flex flex-wrap gap-1.5">
            {posts.map((post) => (
              <PostChip key={`${post.platform}-${post.post_format}`} post={post} campaign={campaign} />
            ))}
          </ul>
        )}

        {hasActions && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            {live.map(({ post, url }) => {
              const name = platformName(post.platform);
              return (
                <a
                  key={`live-${post.platform}`}
                  href={url}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`View live on ${name}, opens in a new tab`}
                  className={cn(RAISED, INLINE_LINK)}
                >
                  {live.length > 1 ? `View live on ${name}` : "View live"}
                  <ExternalLink className="size-3.5 shrink-0" aria-hidden="true" />
                </a>
              );
            })}
            {toCheck.map((platform) => (
              <Link key={`check-${platform}`} href={postHref(campaign.id, platform)} className={cn(RAISED, INLINE_LINK)}>
                Go to {platformName(platform)} post<span className="sr-only">: {title}</span>
              </Link>
            ))}
            {canRevoice && (
              <span className={RAISED}>
                <RevoiceButton campaignId={campaign.id} campaignTitle={title} />
              </span>
            )}
            {wentWrong && (
              <span className={RAISED}>
                <Button href={href} variant="secondary" size="sm">
                  See what happened<span className="sr-only">: {title}</span>
                </Button>
              </span>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}
