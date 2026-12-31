/**
 * Words for the Content list (s26): filter options, the source line, the
 * time line and the per-post chips. Pure functions, so the row and its tests
 * read the same strings.
 */
import { FORMAT_LABELS } from "@/lib/formatHint";
import { isSameMinute } from "@/lib/campaignRuns";
import { platformName } from "@/lib/publishReadiness";
import { campaignDisplayStatus, formatScheduledDetail, nextServerTime, postDisplayStatus, statusLabel } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import type { CampaignListItem, CampaignListPost, CampaignSource, PostFormat } from "@/lib/types";

export interface FilterOption {
  value: string;
  label: string;
}

/**
 * Kit 2.2 filter options. Values are the list API's display keys; "" is All.
 * Writing and Publishing are transient, so they show in the list but are not filters.
 */
export const STATUS_FILTERS: FilterOption[] = [
  { value: "", label: "All" },
  { value: "needs_review", label: statusLabel("campaign", "needs_review") },
  { value: "approved", label: statusLabel("campaign", "approved") },
  { value: "scheduled", label: statusLabel("campaign", "scheduled") },
  { value: "published", label: statusLabel("campaign", "published") },
  { value: "partially_published", label: statusLabel("campaign", "partly_published") },
  { value: "failed", label: statusLabel("campaign", "failed") },
  { value: "rejected", label: statusLabel("campaign", "rejected") },
];

/** Stored statuses older links still carry, read as the display key they filter to. */
const STORED_STATUS_ALIASES: Record<string, string> = { pending_approval: "needs_review" };

/** The status filter value for the URL's `status`, or "" (All) when unknown. */
export function statusFilterValue(raw: string | null | undefined): string {
  const value = raw ?? "";
  const key = Object.hasOwn(STORED_STATUS_ALIASES, value) ? STORED_STATUS_ALIASES[value] : value;
  return STATUS_FILTERS.some((o) => o.value === key) ? key : "";
}

const FILTER_PLATFORMS = [
  "x",
  "linkedin",
  "instagram",
  "facebook_page",
  "threads",
  "youtube",
  "wordpress",
  "wordpress-com",
  "webflow",
  "github_pages",
];

export const PLATFORM_FILTERS: FilterOption[] = [
  { value: "", label: "All platforms" },
  ...FILTER_PLATFORMS.map((p) => ({ value: p, label: platformName(p) })),
];

/** As in the format names, with Short next to the other vertical video. */
const FILTER_FORMATS = (Object.keys(FORMAT_LABELS) as PostFormat[])
  .filter((f) => f !== "short")
  .flatMap((f): PostFormat[] => (f === "reel" ? [f, "short"] : [f]));

export const FORMAT_FILTERS: FilterOption[] = [
  { value: "", label: "All formats" },
  ...FILTER_FORMATS.map((f) => ({ value: f, label: FORMAT_LABELS[f] })),
];

const SOURCE_LABELS: Record<CampaignSource, string> = {
  notes: "From notes",
  media: "From media",
  clip: "From a clip",
  plan: "Plan My Week",
};

export const SOURCE_FILTERS: FilterOption[] = [
  { value: "", label: "All sources" },
  { value: "notes", label: "Notes" },
  { value: "media", label: "Media" },
  { value: "clip", label: "Clips" },
  { value: "plan", label: "Plan My Week" },
];

/** Keeps a URL value only when it is one of the options. */
export function optionValue(options: FilterOption[], raw: string | null | undefined): string {
  const value = raw ?? "";
  return options.some((o) => o.value === value) ? value : "";
}

/** "From notes", "From media", "From a clip" or "Plan My Week". */
export function sourceLabel(source: CampaignSource | null | undefined): string {
  return source && Object.hasOwn(SOURCE_LABELS, source) ? SOURCE_LABELS[source] : SOURCE_LABELS.notes;
}

function formatName(format: string): string {
  return Object.hasOwn(FORMAT_LABELS, format) ? FORMAT_LABELS[format as PostFormat] : format;
}

/** "Instagram Reel". */
export function postName(post: Pick<CampaignListPost, "platform" | "post_format">): string {
  return `${platformName(post.platform)} ${formatName(post.post_format)}`;
}

/** The post was sent and the platform never answered: it may be live. */
export function hasUnknownResult(
  campaign: Pick<CampaignListItem, "unknown_result_platforms">,
  platform: string,
): boolean {
  return !!campaign.unknown_result_platforms?.includes(platform);
}

/** The posts a row shows: one of a platform removed from the Campaign only when it went out. */
export function shownPosts(campaign: CampaignListItem): CampaignListPost[] {
  return (campaign.posts ?? []).filter(
    (p) =>
      !campaign.excluded_platforms?.includes(p.platform) ||
      p.status === "published" ||
      !!campaign.published_platforms?.includes(p.platform),
  );
}

/** An approved Campaign, whatever its other posts do right now. */
const GOES_ON: ReadonlySet<string> = new Set(["approved", "scheduled", "publishing"]);

/** The display key of one post on a row (kit 2.3), from its stored status and the Campaign's. */
export function postChipStatus(post: CampaignListPost, campaign: CampaignListItem, now: Date = new Date()): string {
  const campaignStatus = campaignDisplayStatus(campaign, now);
  const unknownResult = hasUnknownResult(campaign, post.platform);
  if (unknownResult) return postDisplayStatus({ unknownResult, included: true }).key;
  // Others still wait or go out: then the Campaign itself says that this one failed.
  const failedBefore = !!campaign.failed_platforms?.includes(post.platform);
  // A post left out of the scheduled run stays Approved, not Scheduled.
  if (post.status === "pending" && !post.scheduled_at && !failedBefore && campaignStatus.key === "scheduled") return "approved";
  const live = !!campaign.published_platforms?.includes(post.platform);
  // A failed post with a new time waits again.
  const failed = post.status === "failed" || (GOES_ON.has(campaignStatus.key) && failedBefore);
  const status = failed && !live ? (post.scheduled_at ? "pending" : "failed") : post.status;
  // Others went out before: a post whose time is still ahead waits, it did not fail.
  const at = serverDate(post.scheduled_at);
  if (campaignStatus.key === "partly_published" && status === "pending" && !live && at && at > now) return "scheduled";
  return postDisplayStatus({ status, live, included: true, campaign: campaignStatus }).key;
}

/** "Instagram Reel, Published". */
export function postChipLabel(post: CampaignListPost, campaign: CampaignListItem, now: Date = new Date()): string {
  const label = statusLabel("post", postChipStatus(post, campaign, now));
  return label ? `${postName(post)}, ${label}` : postName(post);
}

export interface RowTime {
  /** "Published Thu 18 Jun 2026, 9:02 AM", "Blog scheduled Thu 18 Jun 2026, 9:00 AM" or "Created 3 Dec". */
  label: string;
  /** The words before the date, for the visible prefix. */
  prefix:
    | "Published"
    | "Scheduled"
    | "Goes out next:"
    | "Was due:"
    | "Blog scheduled"
    | "Posts and Blog scheduled"
    | "Blog was due"
    | "Created";
  /** What goes out at this time, when not everything does: "Instagram Reel, Threads Post". */
  what?: string;
  /** The formatted date part. */
  text: string;
  /** ISO time for the `time` element. */
  iso: string;
}

const CREATED_DAY = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });
const CREATED_DAY_YEAR = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

function serverDate(iso: string | null | undefined): Date | undefined {
  if (!iso) return undefined;
  const date = asUtcDate(iso);
  return Number.isNaN(date.getTime()) ? undefined : date;
}

function timed(prefix: RowTime["prefix"], iso: string | null | undefined): RowTime | undefined {
  const at = serverDate(iso);
  const text = formatScheduledDetail(iso);
  return at && text ? { prefix, text, label: `${prefix} ${text}`, iso: at.toISOString() } : undefined;
}

/** When the posts that are not out yet go out next, and which they are when the others have another time. */
function nextPosts(campaign: CampaignListItem, now: Date): { at: string; posts: CampaignListPost[] } | null {
  const { status } = campaign;
  if (status === "published" || status === "rejected") return null;
  const waiting = (campaign.posts ?? []).filter(
    (p) => p.status !== "published" && p.scheduled_at && !hasUnknownResult(campaign, p.platform),
  );
  if (waiting.length > 0) {
    const at = waiting.map((p) => p.scheduled_at!).sort((a, b) => asUtcDate(a).getTime() - asUtcDate(b).getTime())[0];
    const next = waiting.filter((p) => isSameMinute(p.scheduled_at, at));
    return { at, posts: campaign.published_at || next.length < waiting.length ? next : [] };
  }
  const waits = status === "approved" || status === "pending_approval";
  const at = waits ? nextServerTime([campaign.scheduled_at], now) : null;
  return at ? { at, posts: [] } : null;
}

/**
 * The times a row shows, earliest first after "Published": when the posts went
 * out, what goes out next and when, and the Blog's own time by name while it
 * waits, also a passed one (a held Campaign). With none, when it was created.
 */
export function rowTimes(campaign: CampaignListItem, now: Date = new Date()): RowTime[] {
  const published = timed("Published", campaign.published_at);
  const next = nextPosts(campaign, now);
  const blogAt = campaign.status === "rejected" ? undefined : serverDate(campaign.article_scheduled_at);
  const late = !!next && asUtcDate(next.at) <= now;
  const together = !!next && !!blogAt && blogAt > now && isSameMinute(next.at, campaign.article_scheduled_at);
  let posts: RowTime | undefined;
  if (next && (next.posts.length > 0 || published)) {
    const time = timed(late ? "Was due:" : "Goes out next:", next.at);
    const what = [...next.posts.map(postName), ...(together ? ["Blog"] : [])].join(", ");
    posts = time && what ? { ...time, what, label: `${time.prefix} ${what}, ${time.text}` } : time;
  } else if (next) {
    posts = timed(late ? "Was due:" : together ? "Posts and Blog scheduled" : "Scheduled", next.at);
  }
  const blog = together
    ? undefined
    : timed(blogAt && blogAt <= now ? "Blog was due" : "Blog scheduled", blogAt && campaign.article_scheduled_at);
  const times = [posts, blog].filter((t): t is RowTime => !!t).sort((a, b) => a.iso.localeCompare(b.iso));
  if (published) times.unshift(published);
  if (times.length > 0) return times;

  const created = serverDate(campaign.created_at);
  if (!created) return [];
  const text = (created.getFullYear() === now.getFullYear() ? CREATED_DAY : CREATED_DAY_YEAR).format(created);
  return [{ prefix: "Created", text, label: `Created ${text}`, iso: created.toISOString() }];
}

/** True when any list filter or the search is set. */
export function hasActiveFilters(filters: {
  status: string;
  platform: string;
  postFormat: string;
  source: string;
  q: string;
}): boolean {
  return Boolean(filters.status || filters.platform || filters.postFormat || filters.source || filters.q.trim());
}
