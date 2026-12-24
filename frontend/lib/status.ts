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
import { isPublishJobOpen } from "@/lib/publishJob";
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

export const STATUS_CONFIG: Record<StatusDomain, Record<string, StatusEntry>> = {
  // Kit 2.2
  campaign: {
    writing,
    publishing,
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

const SCHEDULED_DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });
const SCHEDULED_TIME = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" });

function pick(parts: Intl.DateTimeFormatPart[], type: Intl.DateTimeFormatPartTypes): string {
  return parts.find((p) => p.type === type)?.value ?? "";
}

/**
 * "Thu 18 Jun, 9:00 AM" in local time; undefined for a missing or invalid
 * date. The server sends naive UTC, so the value is read with `asUtcDate`.
 * Also used for when a post was published ("Published Thu 18 Jun, 9:02 AM.").
 */
export function formatScheduledDetail(iso: string | null | undefined): string | undefined {
  const date = parseServerDate(iso);
  if (!date) return undefined;
  // Built from parts so ICU punctuation and spacing differences never leak in.
  const day = SCHEDULED_DAY.formatToParts(date);
  const time = SCHEDULED_TIME.formatToParts(date);
  return `${pick(day, "weekday")} ${pick(day, "day")} ${pick(day, "month")}, ${pick(time, "hour")}:${pick(time, "minute")} ${pick(time, "dayPeriod")}`;
}

/** Own-key lookup, so "constructor" or "toString" never resolve to inherited values. */
function lookup(table: Record<string, string>, key: string): string | undefined {
  return Object.hasOwn(table, key) ? table[key] : undefined;
}

export interface CampaignStatusInput {
  status: string;
  generation_job_status?: string | null;
  publish_job?: { status: string; error_details: string | null } | null;
  scheduled_at?: string | null;
}

/** Kit 2.2, first match wins. */
export function campaignDisplayStatus(campaign: CampaignStatusInput, now: Date = new Date()): DisplayStatus {
  const gen = campaign.generation_job_status;
  if (gen === "pending" || gen === "in_progress") return { key: "writing" };
  if (isPublishJobOpen(campaign.publish_job)) return { key: "publishing" };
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
      const at = parseServerDate(campaign.scheduled_at);
      const jobScheduled = campaign.publish_job?.status === "scheduled";
      const atInFuture = !!at && at.getTime() > now.getTime();
      if (jobScheduled || atInFuture) {
        // A past scheduled_at is not the time the scheduled job will run: no detail.
        const detail = atInFuture ? formatScheduledDetail(campaign.scheduled_at) : undefined;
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

export interface PostStatusInput {
  /** `campaign_posts.status`: pending, published or failed. */
  status?: string | null;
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
  if (post.status === "published") return { key: "published" };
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
