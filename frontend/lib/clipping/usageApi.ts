/**
 * This month's clipping usage and limits (Epic 31, Story 31.11).
 * Backend: `GET /clipping/usage` (`app/routers/clipping_usage.py`). Injected as
 * `ClippingUsageApi` so components are tested without a network. Limit
 * refusals (`TRANSCRIPTION_LIMIT`, `SUGGESTION_LIMIT`, `DURATION_LIMIT`) carry
 * `error.detail.resets_on` and `upgrade_url`; `limitRefusal` reads them.
 */

import { APIError, fetchAPI } from "@/lib/api";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";

export interface ClippingUsage {
  plan: string;
  plan_label: string;
  /** First day of this UTC month, `YYYY-MM-DD`. */
  month: string;
  /** First day of next UTC month, `YYYY-MM-DD`: when the allowances reset. */
  resets_on: string;
  max_recording_seconds: number;
  /** Share of an allowance at which the UI says "nearly used" (0.8). */
  near_limit_share: number;
  transcription: {
    /** Null means no limit. */
    limit_seconds: number | null;
    used_seconds: number;
    /** Held by transcriptions still running. */
    reserved_seconds: number;
    remaining_seconds: number | null;
  };
  suggestions: {
    limit_runs: number | null;
    used_runs: number;
    remaining_runs: number | null;
  };
  clients: {
    /** Null groups deleted Clients. */
    client_id: string | null;
    client_name: string | null;
    transcribed_seconds: number;
    recordings: number;
    suggestion_runs: number;
  }[];
  upgrade_url: string;
}

export interface ClippingUsageApi {
  usage(): Promise<ClippingUsage>;
}

export const clippingUsageApi: ClippingUsageApi = {
  usage: () => fetchAPI<ClippingUsage>("/clipping/usage"),
};

/** Where every refusal and usage line points to choose a plan. */
export { CHOOSE_PLAN_HREF };

export type AllowanceState = "unlimited" | "ok" | "near" | "at";

/** How full an allowance is. `used` includes anything held by running work. */
export function allowanceState(used: number, limit: number | null, nearShare = 0.8): AllowanceState {
  if (limit === null) return "unlimited";
  if (limit <= 0 || used >= limit) return "at";
  if (used >= limit * nearShare) return "near";
  return "ok";
}

/** Whole minutes in words: "2 hours 5 minutes", "45 minutes", "1 hour". */
export function formatMinutes(seconds: number, roundUp = false): string {
  const value = Math.max(0, seconds) / 60;
  const minutes = roundUp ? Math.ceil(value - 1e-9) : Math.floor(value + 1e-9);
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const parts: string[] = [];
  if (hours) parts.push(`${hours} hour${hours === 1 ? "" : "s"}`);
  if (rest || !hours) parts.push(`${rest} minute${rest === 1 ? "" : "s"}`);
  return parts.join(" ");
}

const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

/** `2027-01-01` to "1 January 2027" (the date is a UTC calendar day). */
export function formatResetDate(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!match) return iso;
  const month = MONTHS[Number(match[2]) - 1];
  return month ? `${Number(match[3])} ${month} ${match[1]}` : iso;
}

export interface LimitRefusal {
  code: "TRANSCRIPTION_LIMIT" | "SUGGESTION_LIMIT" | "DURATION_LIMIT";
  /** The server's plain message: limit, usage, reset and what to do. */
  message: string;
  /** Null for a lapsed or unread plan (waiting for the reset would not help). */
  resetsOn: string | null;
  /** The plan the server checked (`detail.plan`), when it said. */
  plan: string | null;
  /** Null when the plan could not be read (a temporary failure: try again, no upgrade). */
  upgradeHref: string | null;
}

const LIMIT_CODES = new Set(["TRANSCRIPTION_LIMIT", "SUGGESTION_LIMIT", "DURATION_LIMIT"]);

/** A plan-limit refusal from the server, or null for any other error. */
export function limitRefusal(err: unknown): LimitRefusal | null {
  if (!(err instanceof APIError) || !LIMIT_CODES.has(err.code)) return null;
  const detail = err.detail ?? {};
  const resets = typeof detail.resets_on === "string" ? detail.resets_on : null;
  // Only a same-site path is followed; anything else falls back to the plan picker.
  const raw = detail.upgrade_url;
  const url = typeof raw === "string" && /^\/(?![/\\])/.test(raw) ? raw : CHOOSE_PLAN_HREF;
  const plan = typeof detail.plan === "string" ? detail.plan : null;
  return {
    code: err.code as LimitRefusal["code"],
    message: err.message,
    resetsOn: resets,
    plan,
    upgradeHref: plan === "unverified" ? null : url,
  };
}

/** The reset sentence, unless the server's message already says the date. */
export function resetSentence(refusal: LimitRefusal, lead: string): string | null {
  if (!refusal.resetsOn) return null;
  const date = formatResetDate(refusal.resetsOn);
  return refusal.message.includes(date) ? null : `${lead} ${date}.`;
}
