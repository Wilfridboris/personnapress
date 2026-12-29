/**
 * One status set (UX kit section 2). Each object has one mapping table: the
 * backend state goes through a derive helper, the result goes to StatusBadge.
 * No page keeps its own status map.
 */
import {
  Check,
  CircleAlert,
  CircleCheck,
  CircleSlash,
  Clock,
  Eye,
  EyeOff,
  Loader2,
  TriangleAlert,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { isBeingSent } from "@/lib/publishJob";
import { asUtcDate } from "@/lib/utcDate";

export type StatusDomain =
  | "campaign"
  | "post"
  | "plan"
  | "clip"
  | "export"
  | "recording"
  | "article"
  | "connection"
  | "subscription"
  | "access";

export type StatusFamily = "act" | "moving" | "waiting" | "done" | "problem" | "closed" | "partly";

export interface StatusEntry {
  label: string;
  family: StatusFamily;
  icon?: LucideIcon;
  /** Closed entries that are a choice, not a refusal: no line-through. */
  plain?: boolean;
}

/** A display key from the tables below plus optional detail text. */
export interface DisplayStatus {
  key: string;
  detail?: string;
}

const writing: StatusEntry = { label: "Writing", family: "moving", icon: Loader2 };
const publishing: StatusEntry = { label: "Publishing", family: "moving", icon: Loader2 };
const failed: StatusEntry = { label: "Failed", family: "problem", icon: CircleAlert };
const published: StatusEntry = { label: "Published", family: "done", icon: CircleCheck };
const needsReview: StatusEntry = { label: "Needs review", family: "act", icon: Eye };
const approved: StatusEntry = { label: "Approved", family: "waiting", icon: Check };
const scheduled: StatusEntry = { label: "Scheduled", family: "waiting", icon: Clock };
// Sent, but the platform never answered: the person looks and says.
const mayBeLive: StatusEntry = { label: "May be live", family: "act", icon: Eye };

export const STATUS_CONFIG: Record<StatusDomain, Record<string, StatusEntry>> = {
  // Kit 2.2
  campaign: {
    writing,
    publishing,
    may_be_live: mayBeLive,
    failed,
    partly_published: { label: "Partly published", family: "partly", icon: TriangleAlert },
    published,
    rejected: { label: "Rejected", family: "closed", icon: CircleSlash },
    scheduled,
    approved,
    needs_review: needsReview,
  },
  // Kit 2.3
  post: {
    not_included: { label: "Not included", family: "closed", plain: true },
    writing,
    processing_video: { label: "Processing video", family: "moving", icon: Loader2 },
    publishing,
    needs_review: needsReview,
    approved,
    scheduled,
    published,
    may_be_live: mayBeLive,
    failed,
    rejected: { label: "Rejected", family: "closed", icon: CircleSlash },
  },
  // Kit 2.4
  plan: {
    writing,
    needs_review: needsReview,
    approved,
    failed,
  },
  // Kit 2.5, clip review
  clip: {
    to_review: { label: "To review", family: "act", icon: Eye },
    kept: { label: "Kept", family: "waiting", icon: Check },
    discarded: { label: "Discarded", family: "closed", icon: CircleSlash },
  },
  // Kit 2.5, clip export
  export: {
    exporting: { label: "Exporting", family: "moving", icon: Loader2 },
    exported: { label: "Exported", family: "waiting", icon: Check },
    export_failed: { label: "Export failed", family: "problem", icon: CircleAlert },
  },
  // Kit 2.5, recording
  recording: {
    uploading: { label: "Uploading", family: "moving", icon: Loader2 },
    ready_to_transcribe: { label: "Ready to transcribe", family: "act" },
    transcribing: { label: "Transcribing", family: "moving", icon: Loader2 },
    transcribed: { label: "Transcribed", family: "waiting", icon: Check },
    failed,
    audio_expired: { label: "Audio expired", family: "closed", plain: true },
  },
  // Kit 2.6
  article: {
    published,
    scheduled,
    hidden: { label: "Hidden", family: "waiting", icon: EyeOff },
  },
  // Kit 2.7
  connection: {
    connected: { label: "Connected", family: "done", icon: CircleCheck },
    reconnect_needed: { label: "Reconnect needed", family: "act" },
    missing_permission: { label: "Missing permission", family: "act" },
    not_connected: { label: "Not connected", family: "closed", plain: true },
  },
  // Kit 2.8
  subscription: {
    trial: { label: "Trial", family: "waiting", icon: Clock },
    active: { label: "Active", family: "done", icon: CircleCheck },
    payment_due: { label: "Payment due", family: "act" },
    canceled: { label: "Canceled", family: "closed", plain: true },
    trial_ended: { label: "Trial ended", family: "problem", icon: CircleAlert },
  },
  // Kit 2.9
  access: {
    expires_soon: { label: "Expires soon", family: "act" },
    expired: { label: "Expired", family: "closed", plain: true },
    revoked: { label: "Revoked", family: "closed", plain: true },
  },
};

export function statusEntry(domain: StatusDomain, key: string): StatusEntry | undefined {
  const table = STATUS_CONFIG[domain];
  if (!table || !Object.hasOwn(table, key)) return undefined;
  return table[key];
}

/** The label for a display key, or "" when the key is unknown. */
export function statusLabel(domain: StatusDomain, key: string): string {
  return statusEntry(domain, key)?.label ?? "";
}

function parseDate(iso: string | null | undefined): Date | undefined {
  if (!iso) return undefined;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? undefined : date;
}

/** A server datetime (naive UTC) as a Date; undefined when missing or invalid. */
function parseServerDate(iso: string | null | undefined): Date | undefined {
  if (!iso) return undefined;
  const date = asUtcDate(iso);
  return Number.isNaN(date.getTime()) ? undefined : date;
}

// Own names: Intl writes "Sept" or "Sep" depending on the browser.
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Thu 18 Jun 2026, 9:00 AM" in local time: the one way this app writes a time (kit 2.2). */
export function formatDateTime(date: Date): string {
  const hours = date.getHours();
  const minutes = String(date.getMinutes()).padStart(2, "0");
  return (
    `${WEEKDAYS[date.getDay()]} ${date.getDate()} ${MONTHS[date.getMonth()]} ${date.getFullYear()}, ` +
    `${hours % 12 || 12}:${minutes} ${hours < 12 ? "AM" : "PM"}`
  );
}

/**
 * `formatDateTime` for a server time (naive UTC, read with `asUtcDate`);
 * undefined for a missing or invalid one. Also used for when a post was
 * published ("Published Thu 18 Jun 2026, 9:02 AM.").
 */
export function formatScheduledDetail(iso: string | null | undefined): string | undefined {
  const date = parseServerDate(iso);
  return date && formatDateTime(date);
}

const ZONE = new Intl.DateTimeFormat("en-US", { timeZoneName: "short" });

/** The reader's time zone on that day, for example "EST" or "GMT+1". */
export function timeZoneLabel(iso: string | null | undefined): string | undefined {
  const date = parseServerDate(iso);
  return date && ZONE.formatToParts(date).find((p) => p.type === "timeZoneName")?.value;
}

/** The parts of the world whose zone names end in a city ("America/Toronto"). */
const CITY_ZONE = /^(?:Africa|America|Asia|Atlantic|Australia|Europe|Indian|Pacific)\/(?:.*\/)?([^/]+)$/;

/**
 * "Times are in Toronto time." The zone by its city, never an abbreviation or
 * an offset: those are different before and after the clocks change.
 */
export function timeZoneText(zone: string = Intl.DateTimeFormat().resolvedOptions().timeZone): string {
  const city = CITY_ZONE.exec(zone)?.[1].replaceAll("_", " ");
  return `Times are in ${city ? `${city} time` : zone}`;
}

/** Kit 2.6. A scheduled article is a hidden one with a time. */
export function articleDisplayStatus(article: { status: string; scheduled_at?: string | null }): DisplayStatus {
  return { key: article.status === "hidden" && article.scheduled_at ? "scheduled" : article.status };
}

/** The earlier of the given server times that is still ahead of `now`, or null. */
export function nextServerTime(times: (string | null | undefined)[], now: Date = new Date()): string | null {
  let next: { iso: string; at: number } | null = null;
  for (const iso of times) {
    const at = parseServerDate(iso)?.getTime();
    if (!iso || at === undefined || at <= now.getTime()) continue;
    if (!next || at < next.at) next = { iso, at };
  }
  return next?.iso ?? null;
}

/** Own-key lookup, so "constructor" or "toString" never resolve to inherited values. */
function lookup(table: Record<string, string>, key: string): string | undefined {
  return Object.hasOwn(table, key) ? table[key] : undefined;
}

export interface CampaignStatusInput {
  status: string;
  generation_job_status?: string | null;
  publish_job?: { status: string; error_details: string | null } | null;
  /** The posts that are being sent right now. */
  publishing_platforms?: string[];
  /** When the social posts go out. */
  scheduled_at?: string | null;
  /** When the Blog article goes out. */
  article_scheduled_at?: string | null;
}

/** Kit 2.2, first match wins. */
export function campaignDisplayStatus(campaign: CampaignStatusInput, now: Date = new Date()): DisplayStatus {
  const gen = campaign.generation_job_status;
  if (gen === "pending" || gen === "in_progress") return { key: "writing" };
  if (isBeingSent(campaign)) return { key: "publishing" };
  switch (campaign.status) {
    case "failed":
      return { key: "failed" };
    case "partially_published":
      return { key: "partly_published" };
    case "published":
      return { key: "published" };
    case "rejected":
      return { key: "rejected" };
    case "approved": {
      const jobScheduled = campaign.publish_job?.status === "scheduled";
      // The posts and the Blog each have a time: the badge shows what goes out first.
      // The Blog's time is cleared when it goes out, so a passed one still waits.
      const next = nextServerTime([campaign.scheduled_at, campaign.article_scheduled_at], now);
      if (jobScheduled || next || campaign.article_scheduled_at) {
        // A past scheduled_at is not the time the scheduled job will run: no detail.
        const detail = formatScheduledDetail(next);
        return detail ? { key: "scheduled", detail } : { key: "scheduled" };
      }
      return { key: "approved" };
    }
    case "pending_approval":
      return { key: "needs_review" };
    default:
      return { key: campaign.status };
  }
}

/** Publish results that are not a failure: the post is out, or there was nothing to post. */
const NOT_FAILED_RESULTS = new Set(["success", "success_text_only", "already_published", "skipped"]);
/** Keys of a publish job's results that are not platforms. */
const JOB_LEVEL_RESULT_KEYS = new Set(["general", "error"]);

export interface CampaignBadgeInput extends CampaignStatusInput {
  unknown_result_platforms?: string[];
  excluded_platforms?: string[];
  published_platforms?: string[];
  /** Platforms whose post failed, as the server counts them. */
  failed_platforms?: string[];
  /** Why the last publish failed as a whole (detail only). */
  publish_failure_reason?: string | null;
  /** The posts of a Content list row. */
  posts?: { platform: string; status: string }[];
}

/** True when nothing is known to have failed: every post that is not out only waits for the person's answer. */
export function onlyUnknownResults(campaign: CampaignBadgeInput): boolean {
  const unknown = campaign.unknown_result_platforms ?? [];
  if (unknown.length === 0 || campaign.publish_failure_reason?.trim()) return false;
  if (campaign.failed_platforms && campaign.failed_platforms.length > 0) return false;
  const answered = new Set([...unknown, ...(campaign.excluded_platforms ?? []), ...(campaign.published_platforms ?? [])]);
  if ((campaign.posts ?? []).some((p) => p.status !== "published" && !answered.has(p.platform))) return false;
  try {
    const results = JSON.parse(campaign.publish_job?.error_details ?? "{}") as Record<string, string>;
    return Object.entries(results).every(
      ([key, value]) => JOB_LEVEL_RESULT_KEYS.has(key) || NOT_FAILED_RESULTS.has(value) || answered.has(key),
    );
  } catch {
    return false;
  }
}

/**
 * What the Campaign's own badge says. As `campaignDisplayStatus`, but a Campaign
 * that failed only because no platform answered reads "May be live". Only for
 * badges: what the page allows still follows `campaignDisplayStatus`.
 */
export function campaignBadgeStatus(campaign: CampaignBadgeInput, now: Date = new Date()): DisplayStatus {
  const status = campaignDisplayStatus(campaign, now);
  return status.key === "failed" && onlyUnknownResults(campaign) ? { key: "may_be_live" } : status;
}

export interface PostStatusInput {
  /** `campaign_posts.status`: pending, published or failed. */
  status?: string | null;
  /** The Campaign knows the post is out (`published_platforms`), whatever its own row says. */
  live?: boolean;
  /** Nobody knows whether the post is out (`unknown_result_platforms`). */
  unknownResult?: boolean;
  /** False when the platform is connected but has no post or is not selected. */
  included: boolean;
  /** False while the post's selected video is not ready. */
  videoReady?: boolean;
  /** True while a format draft job runs for this post. */
  draftWriting?: boolean;
  /** False when a running publish does not include this platform. */
  inPublishRun?: boolean;
  /** The Campaign's display status, from campaignDisplayStatus. */
  campaign?: DisplayStatus;
}

/** Kit 2.3. A pending post otherwise inherits the Campaign key. */
export function postDisplayStatus(post: PostStatusInput): DisplayStatus {
  if (!post.included) return { key: "not_included" };
  if (post.unknownResult) return { key: "may_be_live" };
  if (post.live || post.status === "published") return { key: "published" };
  if (post.status === "failed") return { key: "failed" };
  const campaign = post.campaign;
  if (campaign?.key === "writing" || post.draftWriting) return { key: "writing" };
  if (post.videoReady === false) return { key: "processing_video" };
  if (campaign?.key === "publishing") {
    // A platform left out of the running publish stays approved, not publishing.
    return post.inPublishRun === false ? { key: "approved" } : { key: "publishing" };
  }
  // A pending post in a partly published Campaign did not go out.
  if (campaign?.key === "partly_published") return { key: "failed" };
  if (campaign) return campaign;
  return { key: "needs_review" };
}

const PLAN_KEYS: Record<string, string> = {
  pending: "writing",
  generating: "writing",
  ready: "needs_review",
  approved: "approved",
  failed: "failed",
};

/** Kit 2.4. Unknown statuses pass through and render nothing. */
export function planDisplayStatus(status: string): DisplayStatus {
  return { key: lookup(PLAN_KEYS, status) ?? status };
}

const RECORDING_KEYS: Record<string, string> = {
  created: "uploading",
  audio_uploading: "uploading",
  audio_ready: "ready_to_transcribe",
  transcribing: "transcribing",
  transcribed: "transcribed",
  transcription_failed: "failed",
  failed: "failed",
  audio_expired: "audio_expired",
};

/** Kit 2.5, recording. */
export function recordingDisplayStatus(status: string): DisplayStatus {
  return { key: lookup(RECORDING_KEYS, status) ?? status };
}

const SUBSCRIPTION_KEYS: Record<string, string> = {
  trialing: "trial",
  active: "active",
  past_due: "payment_due",
  canceled: "canceled",
  trial_expired: "trial_ended",
};

const DAY_MS = 1000 * 60 * 60 * 24;

/** Whole days left in a trial, rounded up and never below 0; null when the end date does not parse. */
export function trialDaysRemaining(endIso: string | null | undefined, now: Date = new Date()): number | null {
  const end = parseDate(endIso);
  if (!end) return null;
  return Math.max(0, Math.ceil((end.getTime() - now.getTime()) / DAY_MS));
}

/** Kit 2.8. Trial days come from trialDaysRemaining, shared with useTrialDaysRemaining. */
export function subscriptionDisplayStatus(
  subscription: { status: string; billing_cycle_end?: string | null },
  now: Date = new Date(),
): DisplayStatus {
  const key = lookup(SUBSCRIPTION_KEYS, subscription.status) ?? subscription.status;
  if (key !== "trial") return { key };
  const days = trialDaysRemaining(subscription.billing_cycle_end, now);
  if (days === null) return { key };
  const detail = days === 0 ? "ends today" : days === 1 ? "1 day left" : `${days} days left`;
  return { key, detail };
}

/** Access with this long left or less counts as ending soon. */
export const EXPIRES_SOON_MS = 7 * DAY_MS;

/** Kit 2.9, access an AI app has. Null while it is active with more than 7 days left (no badge). */
export function accessDisplayStatus(
  access: { expires_at?: string | null; revoked_at?: string | null },
  now: Date = new Date(),
): DisplayStatus | null {
  if (access.revoked_at) return { key: "revoked" };
  const end = parseServerDate(access.expires_at);
  if (!end) return null;
  const left = end.getTime() - now.getTime();
  if (left <= 0) return { key: "expired" };
  return left <= EXPIRES_SOON_MS ? { key: "expires_soon" } : null;
}

const CLIP_KEYS: Record<string, string> = {
  suggested: "to_review",
  accepted: "kept",
  discarded: "discarded",
};

/** Kit 2.5, clip review: To review, Kept, Discarded. Unknown statuses pass through and render nothing. */
export function clipDisplayStatus(status: string): DisplayStatus {
  return { key: lookup(CLIP_KEYS, status) ?? status };
}

/**
 * Kit 2.5, clip export. `running` is an export running in this tab; `failed`
 * an export in this tab that stopped. Null when the clip has no export yet
 * (no badge). A clip used by a Campaign shows a link, not a badge.
 */
export function exportDisplayStatus(
  clip: { export_state?: string | null },
  running = false,
  failed = false,
): DisplayStatus | null {
  if (running || clip.export_state === "exporting") return { key: "exporting" };
  if (failed || clip.export_state === "failed") return { key: "export_failed" };
  if (clip.export_state === "exported") return { key: "exported" };
  return null;
}
