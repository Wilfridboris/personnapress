import { campaignListTitle } from "@/lib/campaignTitle";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { platformName } from "@/lib/publishReadiness";
import { campaignDisplayStatus } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import type { CampaignListItem } from "@/lib/types";

/** Platforms a Calendar entry (one post) can be on, in filter order. */
export const CALENDAR_PLATFORMS = ["x", "linkedin", "instagram", "facebook_page", "threads"] as const;

export type CalendarEntryKind = "published" | "scheduled";

/** One post on the Calendar, or one "Blog" entry for a blog-only Campaign (s27). */
export interface CalendarEntry {
  id: string;
  campaign: CampaignListItem;
  title: string;
  /** Null for the Blog entry of a blog-only Campaign. */
  platform: string | null;
  /** "Instagram Reel" or "Blog". */
  label: string;
  kind: CalendarEntryKind;
  at: Date;
  /** Needs review with a time: shown faint with a "Needs review" badge. */
  held: boolean;
}

/** Campaign statuses whose stored time no longer goes out. */
const NOT_GOING_OUT = new Set(["published", "failed", "rejected"]);

const TIME = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" });
const CELL_DATE = new Intl.DateTimeFormat("en-US", { month: "long", day: "numeric", year: "numeric" });
const STRIP_DATE = new Intl.DateTimeFormat("en-US", {
  weekday: "long",
  month: "long",
  day: "numeric",
  year: "numeric",
});

/** "YYYY-MM-DD" in the viewer's time zone. */
export function toDateKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** "9:02 AM" in the viewer's time zone. */
export function formatEntryTime(d: Date): string {
  return TIME.format(d);
}

function validDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = asUtcDate(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

function formatLabel(format: string): string {
  return Object.hasOwn(FORMAT_LABELS, format) ? FORMAT_LABELS[format as keyof typeof FORMAT_LABELS] : format;
}

/** The Campaign's title as the list shows it (server derived, else the same rule here). */
export function calendarTitle(campaign: CampaignListItem): string {
  return campaign.title?.trim() || campaignListTitle(campaign);
}

/**
 * Every Calendar entry for these Campaigns: published posts at their
 * `published_at`, scheduled posts at their `scheduled_at`, a blog-only Campaign
 * as one "Blog" entry. With a platform filter, only that platform's posts.
 * Sorted by time.
 */
export function buildCalendarEntries(
  campaigns: CampaignListItem[],
  platform: string | null = null,
  now: Date = new Date(),
): CalendarEntry[] {
  const entries: CalendarEntry[] = [];
  for (const campaign of campaigns) {
    const title = calendarTitle(campaign);
    const held = campaignDisplayStatus(campaign, now).key === "needs_review";
    const posts = campaign.posts ?? [];
    for (const post of posts) {
      if (platform && post.platform !== platform) continue;
      const published = post.status === "published" ? validDate(post.published_at) : null;
      const scheduled = post.status === "pending" ? validDate(post.scheduled_at) : null;
      const at = published ?? scheduled;
      if (!at) continue;
      entries.push({
        id: `${campaign.id}-${post.platform}-${post.post_format}`,
        campaign,
        title,
        platform: post.platform,
        label: `${platformName(post.platform)} ${formatLabel(post.post_format)}`,
        kind: published ? "published" : "scheduled",
        at,
        held: held && !published,
      });
    }
    if (posts.length === 0 && !platform && campaign.campaign_type !== "social_only") {
      const published = validDate(campaign.published_at);
      const scheduled =
        !published && !NOT_GOING_OUT.has(campaign.status) ? validDate(campaign.scheduled_at) : null;
      const at = published ?? scheduled;
      if (at) {
        entries.push({
          id: `${campaign.id}-blog`,
          campaign,
          title,
          platform: null,
          label: "Blog",
          kind: published ? "published" : "scheduled",
          at,
          held: held && !published,
        });
      }
    }
  }
  return entries.sort((a, b) => a.at.getTime() - b.at.getTime());
}

/** Entries grouped by their local day key. */
export function groupEntriesByDay(entries: CalendarEntry[]): Map<string, CalendarEntry[]> {
  const map = new Map<string, CalendarEntry[]>();
  for (const entry of entries) {
    const key = toDateKey(entry.at);
    const day = map.get(key);
    if (day) day.push(entry);
    else map.set(key, [entry]);
  }
  return map;
}

/** "Spring launch, Instagram Reel, published 9:02 AM" (plus ", needs review" when held). */
export function entryAccessibleName(entry: CalendarEntry): string {
  const title = entry.title.length > 80 ? `${entry.title.slice(0, 80).trimEnd()}...` : entry.title;
  const base = `${title}, ${entry.label}, ${entry.kind} ${formatEntryTime(entry.at)}`;
  return entry.held ? `${base}, needs review` : base;
}

function postCount(count: number): string {
  if (count === 0) return "no posts";
  return count === 1 ? "1 post" : `${count} posts`;
}

/** Desktop day cell: "June 17, 2026, 2 posts". */
export function dayCellLabel(date: Date, count: number): string {
  return `${CELL_DATE.format(date)}, ${postCount(count)}`;
}

/** Mobile day strip: "Wednesday, June 17, 2026, 2 posts". */
export function dayStripLabel(date: Date, count: number): string {
  return `${STRIP_DATE.format(date)}, ${postCount(count)}`;
}

/** The month to show from `?month=YYYY-MM`, else the current month. */
export function parseMonthParam(value: string | null, now: Date = new Date()): { year: number; month: number } {
  const match = value ? /^(\d{4})-(\d{2})$/.exec(value) : null;
  if (match) {
    const year = Number(match[1]);
    const month = Number(match[2]) - 1;
    // Before 1970 is never a real Campaign month; treat it as invalid.
    if (year >= 1970 && month >= 0 && month <= 11) return { year, month };
  }
  return { year: now.getFullYear(), month: now.getMonth() };
}

/** "YYYY-MM" for the URL. */
export function monthParam(year: number, month: number): string {
  return `${year}-${String(month + 1).padStart(2, "0")}`;
}

/** The viewer's local month as an ISO range: `from` inclusive, `to` exclusive. */
export function monthRange(year: number, month: number): { from: string; to: string } {
  return {
    from: new Date(year, month, 1).toISOString(),
    to: new Date(year, month + 1, 1).toISOString(),
  };
}

/** A known Calendar platform from `?platform=`, else null (All). */
export function parsePlatformParam(value: string | null): string | null {
  return value && (CALENDAR_PLATFORMS as readonly string[]).includes(value) ? value : null;
}
