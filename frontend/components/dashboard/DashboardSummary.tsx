"use client";

import { useId, type ReactNode } from "react";
import Link from "next/link";
import { ExternalLink } from "lucide-react";
import { useDashboardSummary } from "@/hooks/useDashboardSummary";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { SkeletonGroup } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { CreateChoices } from "@/components/create/CreateChoices";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { DashboardSkeleton } from "@/components/dashboard/DashboardSkeleton";
import { campaignListTitle } from "@/lib/campaignTitle";
import { platformName } from "@/lib/publishReadiness";
import { campaignDisplayStatus, formatScheduledDetail } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import type { DashboardRecentResult, DashboardScheduledItem, DashboardSummary as Summary } from "@/lib/types";

/** A naive UTC server time as text (`formatScheduledDetail`) and as the ISO value of a `time` element. */
export function formatDashboardTime(iso: string | null | undefined): { text: string; iso: string } | undefined {
  const text = formatScheduledDetail(iso);
  return iso && text ? { text, iso: asUtcDate(iso).toISOString() } : undefined;
}

/** Only http and https links become "View live": never javascript: or data:. */
export function safePermalink(permalink: string | null | undefined): string | undefined {
  return permalink && /^https?:\/\//i.test(permalink) ? permalink : undefined;
}

function formatLabel(format: string): string {
  return Object.hasOwn(FORMAT_LABELS, format) ? FORMAT_LABELS[format as keyof typeof FORMAT_LABELS] : format;
}

/**
 * The title of a row. Long titles stop at two lines; the full title stays the link text.
 * On a phone its target is 44px high; the negative margin keeps the row as it looks.
 */
function TitleLink({ href, children }: { href: string; children: string }) {
  return (
    <Link
      href={href}
      className="block min-w-0 font-body text-sm font-medium text-ink break-words hover:underline hover:underline-offset-4 max-md:relative max-md:-my-3 max-md:py-3"
    >
      <span className="line-clamp-2">{children}</span>
    </Link>
  );
}

const ROW = "flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4";

interface SectionProps {
  title: string;
  /** Beside the heading, e.g. the link to the whole set. */
  aside?: ReactNode;
  children: ReactNode;
}

function Section({ title, aside, children }: SectionProps) {
  const headingId = useId();
  return (
    <Card as="section" padding="lg" aria-labelledby={headingId} className="min-w-0">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id={headingId} className="font-display text-2xl font-bold leading-tight text-ink">
          {title}
        </h2>
        {aside}
      </div>
      {children}
    </Card>
  );
}

function NeedsReview({ items, total }: Summary["needs_review"]) {
  const openCreateDialog = useUIStore((s) => s.openCreateDialog);
  return (
    <Section
      title="Needs review"
      aside={
        total > items.length ? (
          <Button variant="quiet" size="sm" href="/campaigns?status=pending_approval" className="-mr-1 min-h-11 px-1 md:min-h-11">
            See all {total} in Content
          </Button>
        ) : undefined
      }
    >
      {items.length === 0 ? (
        <EmptyState
          variant="inline"
          title="Nothing needs review."
          body="New Campaigns appear here when they are written."
          action={{ children: "Create", onClick: openCreateDialog, "aria-haspopup": "dialog" }}
        />
      ) : (
        <ul className="divide-y divide-border border-t border-border">
          {items.map((campaign) => {
            const status = campaignDisplayStatus(campaign);
            return (
              <li key={campaign.id} className={ROW}>
                <TitleLink href={`/campaigns/${campaign.id}`}>{campaignListTitle(campaign)}</TitleLink>
                <StatusBadge domain="campaign" status={status.key} detail={status.detail} className="shrink-0 self-start sm:self-auto" />
              </li>
            );
          })}
        </ul>
      )}
    </Section>
  );
}

/**
 * What a row opens: the article when only the Blog goes out at that time (or
 * there is no Campaign), else the Campaign. Null for a row that names neither.
 */
function scheduledTarget(item: DashboardScheduledItem): { href: string; title: string } | null {
  const { campaign, article } = item;
  if (article && !(campaign && postsGoOut(item))) return { href: `/articles/${article.id}`, title: article.title.trim() || "Untitled article" };
  return campaign ? { href: `/campaigns/${campaign.id}`, title: campaignListTitle(campaign) } : null;
}

/** Whether social posts go out at that time; their platforms can be unknown. */
function postsGoOut({ has_social_posts, platforms }: DashboardScheduledItem): boolean {
  return has_social_posts ?? platforms.some((platform) => platform !== "headless");
}

/** What goes out, in words, when the platform icons do not say it all. */
function scheduledWhat(item: DashboardScheduledItem): string | null {
  if (!postsGoOut(item) || item.platforms.some((platform) => platform !== "headless")) return null;
  return item.article ? "Posts and Blog" : "Posts";
}

/** A Campaign whose posts and Blog go out at different times has two rows. */
function scheduledKey({ campaign, article, scheduled_at }: DashboardScheduledItem): string {
  return `${campaign?.id ?? ""}-${article?.id ?? ""}-${scheduled_at}`;
}

function ScheduledRow({ item }: { item: DashboardScheduledItem }) {
  const when = formatDashboardTime(item.scheduled_at);
  const target = scheduledTarget(item);
  const what = scheduledWhat(item);
  if (!target) return null;
  return (
    <li className="grid grid-cols-1 gap-1 py-3 sm:grid-cols-[11.5rem_1fr] sm:gap-4">
      {when ? (
        <time dateTime={when.iso} className="font-body text-sm font-semibold tabular-nums text-ink">
          {when.text}
        </time>
      ) : (
        <span aria-hidden="true" />
      )}
      <div className="flex min-w-0 flex-col gap-1.5">
        <TitleLink href={target.href}>{target.title}</TitleLink>
        {what && <p className="font-body text-xs text-graphite">{what}</p>}
        {item.platforms.length > 0 && (
          <ul aria-label="Platforms" className="flex flex-wrap items-center gap-2 text-graphite">
            {item.platforms.map((platform) => (
              <li key={platform} className="inline-flex">
                <PlatformIcon platform={platform} className="size-4" />
                <span className="sr-only">{platformName(platform)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </li>
  );
}

function GoingOutNext({ items }: { items: DashboardScheduledItem[] }) {
  return (
    <Section title="Going out next">
      {items.length === 0 ? (
        <EmptyState variant="inline" title="Nothing scheduled." body="Campaigns and articles you schedule appear here." />
      ) : (
        <ul className="divide-y divide-border border-t border-border">
          {items.map((item) => (
            <ScheduledRow key={scheduledKey(item)} item={item} />
          ))}
        </ul>
      )}
    </Section>
  );
}

function ResultRow({ result }: { result: DashboardRecentResult }) {
  const name = platformName(result.platform);
  const published = formatDashboardTime(result.published_at);
  const permalink = safePermalink(result.permalink);
  return (
    <li className={ROW}>
      <div className="flex min-w-0 flex-col gap-1">
        <p className="inline-flex items-center gap-1.5 font-body text-xs font-medium text-graphite">
          <PlatformIcon platform={result.platform} className="size-3.5 shrink-0" />
          {name} {formatLabel(result.post_format)}
        </p>
        <TitleLink href={`/campaigns/${result.campaign_id}`}>{campaignListTitle(result.campaign)}</TitleLink>
        {published && (
          <p className="font-body text-xs text-graphite">
            Published <time dateTime={published.iso}>{published.text}</time>
          </p>
        )}
      </div>
      {permalink && (
        <a
          href={permalink}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`View live on ${name}, opens in a new tab`}
          className="inline-flex min-h-11 shrink-0 items-center gap-1.5 self-start font-body text-sm font-medium text-ink underline underline-offset-4 hover:text-graphite sm:self-auto"
        >
          View live
          <ExternalLink className="size-3.5" aria-hidden="true" />
        </a>
      )}
    </li>
  );
}

function RecentResults({ items }: { items: DashboardRecentResult[] }) {
  return (
    <Section title="Recent results">
      {items.length === 0 ? (
        <EmptyState
          variant="inline"
          title="Nothing published yet."
          body="Published posts appear here with a link to the live post."
        />
      ) : (
        <ul className="divide-y divide-border border-t border-border">
          {items.map((result) => (
            <ResultRow key={`${result.campaign_id}-${result.platform}-${result.post_format}`} result={result} />
          ))}
        </ul>
      )}
    </Section>
  );
}

/** The Dashboard for the active Client: what needs review, what goes out next, what went out. */
export function DashboardSummary() {
  const savedClientId = useClientStore((s) => s.activeClientId);
  const clients = useClientStore((s) => s.clients);
  const isInitialized = useClientStore((s) => s.isInitialized);
  const clientsFailed = useClientStore((s) => s.loadFailed);
  // Once the Client list has loaded, a saved id it does not hold (a deleted
  // Client) is no Client: the shell replaces it, and no request is made for it.
  const activeClientId =
    savedClientId && isInitialized && !clientsFailed && !clients.some((c) => c.id === savedClientId)
      ? null
      : savedClientId;
  const { data, isLoading: isFetchingFirst, isError, refetch } = useDashboardSummary(activeClientId);

  // Until the active Client is known the query is disabled, which TanStack
  // Query does not call loading: without this the empty state shows for a moment.
  const isLoading = isFetchingFirst || (!activeClientId && !isInitialized && !clientsFailed);

  if (isLoading) {
    return (
      <SkeletonGroup label="Dashboard">
        <DashboardSkeleton />
      </SkeletonGroup>
    );
  }

  if (!activeClientId) {
    if (clientsFailed) {
      return (
        <InlineAlert tone="danger">The Dashboard did not load. Refresh the page to try again.</InlineAlert>
      );
    }
    return (
      <EmptyState
        title="No client selected."
        body="Choose a client in the sidebar or create one."
        action={{ href: "/clients/new", children: "New client" }}
      />
    );
  }

  const loadAlert = isError ? (
    <InlineAlert tone="danger" action={{ children: "Try again", onClick: () => void refetch() }}>
      The Dashboard did not load.
    </InlineAlert>
  ) : null;

  if (!data) {
    // No data and no error: a paused or offline query. Keep the skeleton.
    return (
      loadAlert ?? (
        <SkeletonGroup label="Dashboard">
          <DashboardSkeleton />
        </SkeletonGroup>
      )
    );
  }

  if (!data.has_campaigns) {
    return (
      <div className="flex flex-col gap-8">
        {loadAlert}
        {/* Articles written directly in Blog go out without any Campaign. */}
        {data.going_out_next.length > 0 && <GoingOutNext items={data.going_out_next} />}
        <EmptyState title="No Campaigns yet." body="Start from notes, media, a recording or a week plan, or write an article.">
          <CreateChoices />
        </EmptyState>
      </div>
    );
  }

  // A failed refetch keeps the earlier data on screen under the alert.
  return (
    <div className="flex flex-col gap-8">
      {loadAlert}
      <NeedsReview items={data.needs_review.items} total={data.needs_review.total} />
      <div className="grid gap-8 lg:grid-cols-2">
        <GoingOutNext items={data.going_out_next} />
        <RecentResults items={data.recent_results} />
      </div>
    </div>
  );
}
