/**
 * Words for the Content list (s26): filter options, the source line, the
 * time line and the per-post chips. Pure functions, so the row and its tests
 * read the same strings.
 */
import { FORMAT_LABELS } from "@/lib/formatHint";
import { platformName } from "@/lib/publishReadiness";
import { campaignDisplayStatus, formatScheduledDetail, postDisplayStatus, statusLabel } from "@/lib/status";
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
  "wordpress",
  "wordpress-com",
  "webflow",
  "github_pages",
];

export const PLATFORM_FILTERS: FilterOption[] = [
  { value: "", label: "All platforms" },
  ...FILTER_PLATFORMS.map((p) => ({ value: p, label: platformName(p) })),
];

export const FORMAT_FILTERS: FilterOption[] = [
  { value: "", label: "All formats" },
  ...(Object.keys(FORMAT_LABELS) as PostFormat[]).map((f) => ({ value: f, label: FORMAT_LABELS[f] })),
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

/** The display key of one post on a row (kit 2.3), from its stored status and the Campaign's. */
export function postChipStatus(post: CampaignListPost, campaign: CampaignListItem, now: Date = new Date()): string {
  const campaignStatus = campaignDisplayStatus(campaign, now);
  // A post left out of the scheduled run stays Approved, not Scheduled.
  if (post.status === "pending" && !post.scheduled_at && campaignStatus.key === "scheduled") return "approved";
  return postDisplayStatus({ status: post.status, included: true, campaign: campaignStatus }).key;
}

/** "Instagram Reel, Published". */
export function postChipLabel(post: CampaignListPost, campaign: CampaignListItem, now: Date = new Date()): string {
  const label = statusLabel("post", postChipStatus(post, campaign, now));
  return label ? `${postName(post)}, ${label}` : postName(post);
}

export interface RowTime {
  /** "Published Thu 18 Jun, 9:02 AM", "Scheduled Thu 18 Jun, 9:00 AM" or "Created 3 Dec". */
  label: string;
  /** The words before the date, for the visible prefix. */
  prefix: "Published" | "Scheduled" | "Created";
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

/** The time the row shows: first publish, else the scheduled time, else when it was created. */
export function rowTime(campaign: CampaignListItem, now: Date = new Date()): RowTime | undefined {
  const published = serverDate(campaign.published_at);
  const publishedText = formatScheduledDetail(campaign.published_at);
  if (published && publishedText) {
    return { prefix: "Published", text: publishedText, label: `Published ${publishedText}`, iso: published.toISOString() };
  }

  const status = campaign.status;
  if (status !== "published" && status !== "rejected") {
    const postTime = (campaign.posts ?? []).find((p) => p.status === "pending" && p.scheduled_at)?.scheduled_at;
    const campaignAt = serverDate(campaign.scheduled_at);
    const candidate =
      postTime ??
      ((status === "approved" || status === "pending_approval") && campaignAt && campaignAt.getTime() > now.getTime()
        ? campaign.scheduled_at
        : null);
    const at = serverDate(candidate);
    const atText = formatScheduledDetail(candidate);
    if (at && atText) {
      return { prefix: "Scheduled", text: atText, label: `Scheduled ${atText}`, iso: at.toISOString() };
    }
  }

  const created = serverDate(campaign.created_at);
  if (!created) return undefined;
  const text = (created.getFullYear() === now.getFullYear() ? CREATED_DAY : CREATED_DAY_YEAR).format(created);
  return { prefix: "Created", text, label: `Created ${text}`, iso: created.toISOString() };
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
