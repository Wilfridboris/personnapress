import { campaignListTitle } from "@/lib/campaignTitle";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { hasUnknownResult } from "@/lib/contentList";
import { platformName, postHref } from "@/lib/publishReadiness";
import { articleGate } from "@/lib/articleSchedule";
import { articleDisplayStatus, campaignDisplayStatus } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import type { ArticleListItem, CampaignListItem } from "@/lib/types";

/** Platforms a Calendar entry (one post) can be on, in filter order. */
export const CALENDAR_PLATFORMS = ["x", "linkedin", "instagram", "facebook_page", "threads", "youtube"] as const;

/** "sent": it went to the platform, which never answered, so it may be live. */
export type CalendarEntryKind = "published" | "scheduled" | "sent";

/** One post on the Calendar, or one "Blog" entry for an article (s27). */
export interface CalendarEntry {
  id: string;
  /** The page it opens: a post's Campaign, or the article. */
  href: string;
  title: string;
  /** Null for a Blog entry. */
  platform: string | null;
  /** "Instagram Reel" or "Blog". */
  label: string;
  kind: CalendarEntryKind;
  at: Date;
  /** Needs review with a time: shown faint with a "Needs review" badge. */
  held: boolean;
  /** Its time has passed, and it has not gone out. */
  late?: boolean;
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

/** The one Blog entry of an article, or null when it is not published and will not go out. */
function articleEntry(article: ArticleListItem): CalendarEntry | null {
  const { key } = articleDisplayStatus(article);
  if (key !== "published" && key !== "scheduled") return null;
  const gate = articleGate(article);
  if (key === "scheduled" && gate === "rejected") return null;
  const at = validDate(key === "published" ? article.published_at : article.scheduled_at);
  if (!at) return null;
  return {
    id: `article-${article.id}`,
    href: `/articles/${article.id}`,
    title: article.title.trim() || "Untitled article",
    platform: null,
    label: "Blog",
    kind: key,
    at,
    held: key === "scheduled" && gate === "needs_review",
  };
}

/**
 * The Blog entry a Campaign gives when its article is not in the loaded list:
 * the articles did not load, or the blog went to a site outside Blog. Null when
 * the article speaks for itself, so one article never has two entries.
 */
function campaignBlogEntry(
  campaign: CampaignListItem,
  articlesLoaded: boolean,
): Pick<CalendarEntry, "href" | "kind" | "at"> | null {
  if (campaign.campaign_type === "social_only") return null;
  if (articlesLoaded && (campaign.article_status === "published" || campaign.article_scheduled_at)) return null;
  const href = campaign.article_id ? `/articles/${campaign.article_id}` : `/campaigns/${campaign.id}`;
  if (campaign.article_scheduled_at) {
    const at = validDate(campaign.article_scheduled_at);
    return at && campaign.status !== "rejected" ? { href, kind: "scheduled", at } : null;
  }
  if ((campaign.posts ?? []).length > 0) return null;
  const published = validDate(campaign.published_at);
  if (published) {
    // Nobody sees a hidden article, whenever its Campaign was published.
    if (campaign.article_status === "hidden") return null;
    return { href: `/campaigns/${campaign.id}`, kind: "published", at: published };
  }
  const scheduled = NOT_GOING_OUT.has(campaign.status) ? null : validDate(campaign.scheduled_at);
  return scheduled ? { href: `/campaigns/${campaign.id}`, kind: "scheduled", at: scheduled } : null;
}

/**
 * Every Calendar entry: published posts at their `published_at`, scheduled
 * posts at their `scheduled_at`, and each article once as a "Blog" entry. With
 * a platform filter, only that platform's posts. `articles` are those scheduled
 * or published in the range, null when they did not load. Sorted by time.
 */
export function buildCalendarEntries(
  campaigns: CampaignListItem[],
  platform: string | null = null,
  now: Date = new Date(),
  articles: ArticleListItem[] | null = null,
): CalendarEntry[] {
  const entries: CalendarEntry[] = [];
  for (const campaign of campaigns) {
    const title = calendarTitle(campaign);
    const held = campaignDisplayStatus(campaign, now).key === "needs_review";
    for (const post of campaign.posts ?? []) {
      if (platform && post.platform !== platform) continue;
      const published = post.status === "published" ? validDate(post.published_at) : null;
      // A failed post can have a new time while others still go out.
      const scheduled = post.status === "published" ? null : validDate(post.scheduled_at);
      // Nothing sends it again by itself, so only the time it was sent at counts.
      const unknown = !published && hasUnknownResult(campaign, post.platform);
      if (unknown && campaign.excluded_platforms?.includes(post.platform)) continue;
      const sent = unknown ? (validDate(post.sent_at) ?? scheduled ?? validDate(campaign.scheduled_at)) : null;
      const at = unknown ? (sent && sent <= now ? sent : null) : (published ?? scheduled);
      if (!at) continue;
      entries.push({
        id: `${campaign.id}-${post.platform}-${post.post_format}`,
        href: unknown ? postHref(campaign.id, post.platform) : `/campaigns/${campaign.id}`,
        title,
        platform: post.platform,
        label: `${platformName(post.platform)} ${formatLabel(post.post_format)}`,
        kind: published ? "published" : unknown ? "sent" : "scheduled",
        at,
        held: held && !published && !unknown,
      });
    }
    const blog = platform ? null : campaignBlogEntry(campaign, !!articles);
    if (blog) {
      entries.push({
        ...blog,
        id: `${campaign.id}-blog`,
        title,
        platform: null,
        label: "Blog",
        held: held && blog.kind === "scheduled",
      });
    }
  }
  if (!platform) {
    for (const article of articles ?? []) {
      const entry = articleEntry(article);
      if (entry) entries.push(entry);
    }
  }
  return entries
    .map((entry) => (entry.kind === "scheduled" && entry.at <= now ? { ...entry, late: true } : entry))
    .sort((a, b) => a.at.getTime() - b.at.getTime());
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

/** "published 9:02 AM", "scheduled 6:00 PM", "was due 3:27 AM". */
export function entryTimeText(entry: Pick<CalendarEntry, "kind" | "at" | "late">): string {
  return `${entry.late ? "was due" : entry.kind} ${formatEntryTime(entry.at)}`;
}

/** "Spring launch, Instagram Reel, published 9:02 AM" (plus ", needs review" when held, ", may be live" when sent). */
export function entryAccessibleName(entry: CalendarEntry): string {
  const title = entry.title.length > 80 ? `${entry.title.slice(0, 80).trimEnd()}...` : entry.title;
  const base = `${title}, ${entry.label}, ${entryTimeText(entry)}`;
  if (entry.kind === "sent") return `${base}, may be live`;
  return entry.held ? `${base}, needs review` : base;
}

/** "2 posts", "1 article", "2 posts and 1 article", "nothing". */
export function entryCount(entries: Pick<CalendarEntry, "platform">[]): string {
  const articles = entries.filter((e) => e.platform === null).length;
  const posts = entries.length - articles;
  const words = [
    posts > 0 && (posts === 1 ? "1 post" : `${posts} posts`),
    articles > 0 && (articles === 1 ? "1 article" : `${articles} articles`),
  ].filter(Boolean);
  return words.join(" and ") || "nothing";
}

/** "June 17, 2026", the name of a desktop day cell. */
export function dayCellDate(date: Date): string {
  return CELL_DATE.format(date);
}

/** Desktop day cell: "June 17, 2026, 2 posts and 1 article". */
export function dayCellLabel(date: Date, entries: Pick<CalendarEntry, "platform">[]): string {
  return `${dayCellDate(date)}, ${entryCount(entries)}`;
}

/** Mobile day strip: "Wednesday, June 17, 2026, 2 posts and 1 article". */
export function dayStripLabel(date: Date, entries: Pick<CalendarEntry, "platform">[]): string {
  return `${STRIP_DATE.format(date)}, ${entryCount(entries)}`;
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
