"use client";

import { useId, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { ViewLiveLink, isWebUrl } from "@/components/campaigns/ViewLiveLink";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { EmptyState } from "@/components/ui/EmptyState";
import { PlatformUnavailableState } from "./PlatformUnavailableState";
import { PostKind } from "./PostKind";
import { PostTitle } from "./PostTitle";
import type { PostMetricItem, SeriesPoint } from "@/hooks/usePostMetrics";
import { fmt } from "@/lib/formatters";
import {
  NOT_LISTED_NOTE,
  averageWatch,
  counted,
  engagementParts,
  engagementTotal,
  hasNumbers,
  isFromEarlier,
  isStoryOver,
} from "@/lib/postMetrics";
import { platformName } from "@/lib/publishReadiness";
import { formatScheduledDetail } from "@/lib/status";

type PlatformFilter = "all" | "facebook_page" | "instagram" | "threads" | "linkedin";

const FILTER_OPTIONS: { value: PlatformFilter; label: string; platform?: string }[] = [
  { value: "all", label: "All" },
  { value: "facebook_page", label: "Facebook", platform: "facebook_page" },
  { value: "instagram", label: "Instagram", platform: "instagram" },
  { value: "threads", label: "Threads", platform: "threads" },
  { value: "linkedin", label: "LinkedIn", platform: "linkedin" },
];

/** Engagements over time, without the readings that did not give them. */
function engagementValues(series: SeriesPoint[]): number[] {
  return series.map((p) => p.engagements).filter((v): v is number => v != null);
}

function trendLabel(values: number[]): string {
  const first = values[0];
  const last = values[values.length - 1];
  if (last > first * 1.05) return "up";
  if (last < first * 0.95) return "down";
  return "stable";
}

/** `isCurrent`: the newest reading gave the last value; otherwise it is the last one we know. */
function Sparkline({ values, isCurrent }: { values: number[]; isCurrent: boolean }) {
  const max = Math.max(...values, 1);
  const W = 48;
  const H = 20;
  const step = W / (values.length - 1);

  const points = values
    .map((v, i) => `${i * step},${H - (v / max) * H}`)
    .join(" ");

  const trend = trendLabel(values);
  const label = `Engagement trend: ${trend}, ${isCurrent ? "now" : "last known"} ${fmt(values[values.length - 1])}`;

  return (
    <span className="inline-flex max-xl:mt-2">
      <svg width={W} height={H} aria-hidden="true" className="overflow-visible">
        <polyline
          points={points}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinejoin="round"
          strokeLinecap="round"
          // Fewer engagements are news, not an error: no red.
          className={cn(
            trend === "up" && "text-success",
            trend === "down" && "text-ink",
            trend === "stable" && "text-graphite"
          )}
        />
      </svg>
      <span className="sr-only">{label}</span>
    </span>
  );
}

// From xl a table; below it every row is a block of its own, with the column
// names above the numbers. The roles are written out because a table with
// another `display` loses them in some browsers.
// HEAD is joined without cn(): it would take text-label and text-graphite for
// the same thing and drop the first.
const HEAD = "px-4 py-3 text-left font-body text-label text-graphite";
const CELL = "min-w-0 xl:px-4 xl:py-4 xl:align-top";

/**
 * A cell that has nothing to show: blank to the eye, because the reason is
 * under the title, and said to a screen reader. Never `display: none`: the
 * cells after it would move under the wrong header. Below xl it leaves the
 * grid, or keeps its place so that the numbers beside it stay in their column.
 */
function BlankCell({ children, keepsPlace }: { children: string; keepsPlace: boolean }) {
  return (
    <td role="cell" className={cn(CELL, !keepsPlace && "max-xl:sr-only")}>
      <span className="sr-only">{children}</span>
    </td>
  );
}

/** The column name below xl. The header says it from xl, and to a screen reader at every width. */
function PhoneLabel({ children }: { children: string }) {
  return (
    <span aria-hidden="true" className="block font-body text-label text-graphite xl:hidden">
      {children}
    </span>
  );
}

function NumberCell({
  label,
  value,
  details,
  isMissing = value === null,
  keepsPlace,
}: {
  label: string;
  value: number | null;
  details: string[];
  /** The platform did not give the number. False for one that is only left out. */
  isMissing?: boolean;
  keepsPlace: boolean;
}) {
  if (value === null && details.length === 0) return <BlankCell keepsPlace={keepsPlace}>Not given</BlankCell>;
  return (
    <td role="cell" className={CELL}>
      <PhoneLabel>{label}</PhoneLabel>
      {value !== null && (
        <span className="block font-body text-base font-semibold tabular-nums text-ink">{fmt(value)}</span>
      )}
      {/* Without it the people reached would read as the impressions. */}
      {isMissing && <span className="block font-body text-sm leading-6 text-graphite">Not given</span>}
      {details.map((detail) => (
        <span key={detail} className="block font-body text-xs leading-5 text-graphite">
          {detail}
        </span>
      ))}
    </td>
  );
}

function PostRow({ item, now }: { item: PostMetricItem; now: number }) {
  const published = formatScheduledDetail(item.published_at);
  const values = engagementValues(item.series);
  const seen = [
    counted(item.latest_reach, "person reached", "people reached"),
    averageWatch(item.latest_avg_watch_ms),
  ].filter((part): part is string => part !== null);
  const engagements = engagementTotal(item.latest_engagements, [
    item.latest_likes,
    item.latest_comments,
    item.latest_shares,
  ]);
  const isOver = isStoryOver(item, now);
  const hasLink = isOver || isWebUrl(item.permalink);
  const keepsPlace = hasNumbers(item);

  return (
    <tr
      role="row"
      className="relative border-b border-border last:border-0 max-xl:grid max-xl:grid-cols-2 md:max-xl:grid-cols-4 max-xl:gap-x-4 max-xl:gap-y-3 max-xl:p-4"
    >
      {/* `abbr`: a screen reader repeats the title beside each number, not the whole cell. */}
      <th
        role="rowheader"
        scope="row"
        abbr={item.campaign_title}
        className={cn(CELL, "text-left font-normal max-xl:col-span-full md:max-xl:col-span-3")}
      >
        <PostKind post={item} />
        <PostTitle title={item.campaign_title} campaignId={item.campaign_id} />
        {item.campaign_excerpt && (
          <p className="mt-0.5 line-clamp-1 font-body text-xs text-graphite [overflow-wrap:anywhere]">
            {item.campaign_excerpt}
          </p>
        )}
        {published && <p className="mt-0.5 font-body text-xs text-graphite">Published {published}</p>}
        <div className="mt-2 empty:hidden">
          <PlatformUnavailableState post={item} now={now} />
        </div>
      </th>
      <NumberCell label="Impressions" value={item.latest_impressions} details={seen} keepsPlace={keepsPlace} />
      <NumberCell
        label="Engagements"
        value={engagements}
        isMissing={item.latest_engagements == null}
        details={engagementParts(item)}
        keepsPlace={keepsPlace}
      />
      {values.length < 2 ? (
        <BlankCell keepsPlace={keepsPlace && hasLink}>No trend yet</BlankCell>
      ) : (
        <td role="cell" className={CELL}>
          <PhoneLabel>Trend</PhoneLabel>
          <Sparkline values={values} isCurrent={!isFromEarlier(item) && item.series[item.series.length - 1].engagements != null} />
        </td>
      )}
      {hasLink ? (
        <td
          role="cell"
          className={cn(
            CELL,
            "whitespace-nowrap font-body text-sm max-md:self-end md:max-xl:col-start-4 md:max-xl:row-start-1 md:max-xl:justify-self-end md:max-xl:self-start",
          )}
        >
          {isOver ? (
            <span className="text-graphite max-md:inline-flex max-md:min-h-11 max-md:items-center">Ended</span>
          ) : (
            <ViewLiveLink
              href={item.permalink}
              platformName={`${platformName(item.platform)}: ${item.campaign_title}`}
              className="md:inline-flex md:min-h-6 md:items-center"
            />
          )}
        </td>
      ) : (
        <BlankCell keepsPlace={false}>No link</BlankCell>
      )}
    </tr>
  );
}

interface Props {
  items: PostMetricItem[];
  now: number;
}

export function PostMetricsTable({ items, now }: Props) {
  const headingId = useId();
  const [filter, setFilter] = useState<PlatformFilter>("all");
  // Said only after a choice, not when the page opens.
  const [hasFiltered, setHasFiltered] = useState(false);
  const allChipRef = useRef<HTMLButtonElement>(null);

  const choose = (value: PlatformFilter) => {
    setFilter(value);
    setHasFiltered(true);
  };
  // The Clear filters button goes away with the empty state: focus moves to
  // the "All" chip it selected.
  const clearFilters = () => {
    choose("all");
    allChipRef.current?.focus();
  };

  const displayed = items.filter((item) => filter === "all" || item.platform === filter);

  return (
    <section aria-labelledby={headingId}>
      <h2 id={headingId} className="mb-4 font-display text-2xl font-bold leading-tight text-ink">
        Posts
      </h2>

      {/* Platform filter chips */}
      <div
        role="group"
        aria-label="Filter by platform"
        className="flex flex-wrap gap-2 mb-6"
      >
        {FILTER_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            ref={opt.value === "all" ? allChipRef : undefined}
            aria-pressed={filter === opt.value}
            type="button"
            onClick={() => choose(opt.value)}
            className={cn(
              "inline-flex items-center gap-1.5 px-3 py-1.5 font-body text-xs font-medium border transition-colors max-md:min-h-11 max-md:min-w-11 max-md:justify-center",
              filter === opt.value
                ? "bg-ink text-paper border-ink"
                : "bg-white text-ink border-border hover:border-ink"
            )}
          >
            {opt.platform && (
              <PlatformIcon
                platform={opt.platform}
                className="size-3"
                color={filter === opt.value ? "mono" : "brand"}
              />
            )}
            {opt.label}
          </button>
        ))}
      </div>

      <p role="status" className="sr-only">
        {hasFiltered && counted(displayed.length, "post", "posts")}
      </p>

      {displayed.length === 0 ? (
        filter === "all" ? (
          <EmptyState variant="inline" title="No posts to show yet." />
        ) : (
          <EmptyState
            variant="inline"
            title="No posts match this filter."
            action={{ type: "button", onClick: clearFilters, children: "Clear filters" }}
          />
        )
      ) : (
        <table role="table" aria-labelledby={headingId} className="w-full border border-border bg-white text-left max-xl:block">
          <thead role="rowgroup" className="bg-paper-deep max-xl:sr-only">
            <tr role="row" className="border-b border-border">
              <th role="columnheader" scope="col" className={HEAD}>Post</th>
              <th role="columnheader" scope="col" className={`${HEAD} w-48`}>Impressions</th>
              <th role="columnheader" scope="col" className={`${HEAD} w-36`}>Engagements</th>
              <th role="columnheader" scope="col" className={`${HEAD} w-24`}>Trend</th>
              <th role="columnheader" scope="col" className={`${HEAD} w-28`}>Link</th>
            </tr>
          </thead>
          <tbody role="rowgroup" className="max-xl:block">
            {displayed.map((item) => (
              <PostRow key={item.published_post_id} item={item} now={now} />
            ))}
          </tbody>
        </table>
      )}

      {displayed.length > 0 && (
        <div className="mt-3 max-w-prose space-y-1 text-pretty font-body text-xs leading-5 text-graphite">
          {filter === "all" && <p>{NOT_LISTED_NOTE}</p>}
          <p>
            New posts are checked every hour on the first day, every day in the first week, then once a week for 90
            days. Engagements can also include saves, clicks and quotes.
          </p>
        </div>
      )}
    </section>
  );
}
