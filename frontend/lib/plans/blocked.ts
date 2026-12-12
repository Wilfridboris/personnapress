import { APIError } from "@/lib/api";
import { isUnlimited } from "@/lib/plans/limits";
import { BILLING_HREF, CHOOSE_PLAN_HREF } from "@/lib/plans/links";

/**
 * Subscription statuses that cannot create, generate or publish (s37). The
 * backend's `check_trial_not_expired` refuses them with 403 TRIAL_EXPIRED,
 * PAYMENT_DUE or PLAN_CANCELED. Reading data is never blocked.
 */
export type PlanBlockedStatus =
  | "trial_expired"
  | "past_due"
  | "unpaid"
  | "canceled"
  | "incomplete_expired"
  | "paused";

const TRIAL_ENDED = "Your trial has ended. To keep creating and publishing, choose a plan.";
const PAYMENT_DUE = "Your last payment did not go through. Update your payment details to keep creating and publishing.";
const CANCELED = "Your plan is canceled. To keep creating and publishing, choose a plan.";

const BANNER: Record<PlanBlockedStatus, string> = {
  trial_expired: TRIAL_ENDED,
  past_due: PAYMENT_DUE,
  unpaid: PAYMENT_DUE,
  canceled: CANCELED,
  incomplete_expired: CANCELED,
  paused: CANCELED,
};

const SHORT: Record<PlanBlockedStatus, string> = {
  trial_expired: "Your trial has ended.",
  past_due: "Payment due.",
  unpaid: "Payment due.",
  canceled: "Your plan is canceled.",
  incomplete_expired: "Your plan is canceled.",
  paused: "Your plan is canceled.",
};

/** True for a status that blocks creating, generating and publishing. */
export function isPlanBlockedStatus(status: string | null | undefined): status is PlanBlockedStatus {
  return typeof status === "string" && Object.prototype.hasOwnProperty.call(BANNER, status);
}

/** True when the fix is paying, not choosing a plan (payment due, unpaid). */
export function isPaymentDueStatus(status: string | null | undefined): boolean {
  return status === "past_due" || status === "unpaid";
}

/**
 * The one action a blocked plan offers: "Update payment" to Billing when a
 * payment is due, otherwise "See plans" to the plan picker.
 */
export function planBlockedAction(status: string | null | undefined): { label: string; href: string } {
  return isPaymentDueStatus(status)
    ? { label: "Update payment", href: BILLING_HREF }
    : { label: "See plans", href: CHOOSE_PLAN_HREF };
}

/**
 * Why the plan blocks an action, or null when it does not (active, trialing,
 * unknown or still loading). `long` is the banner sentence; `short` (default)
 * is the button `disabledReason`.
 */
export function planBlockedReason(
  status: string | null | undefined,
  form: "short" | "long" = "short",
): string | null {
  if (!isPlanBlockedStatus(status)) return null;
  return form === "long" ? BANNER[status] : SHORT[status];
}

/** The three 403 codes the backend sends for a blocked plan. */
export const PLAN_BLOCKED_CODES = ["TRIAL_EXPIRED", "PAYMENT_DUE", "PLAN_CANCELED"] as const;

/** True when a request was refused because the plan is blocked. */
export function isPlanBlockedError(err: unknown): err is APIError {
  return err instanceof APIError && (PLAN_BLOCKED_CODES as readonly string[]).includes(err.code);
}

/**
 * The quiet usage line for a limited allowance, for example
 * "7 of 10 Campaigns used this month.". Null when the limit is unknown or
 * unlimited: no line is shown for Unlimited.
 */
export function allowanceUsageLine(
  used: number | null | undefined,
  limit: number | null | undefined,
  noun: string,
  period: " this month" | "" = " this month",
): string | null {
  if (typeof limit !== "number" || isUnlimited(limit)) return null;
  if (typeof used !== "number" || Number.isNaN(used)) return null;
  return `${used} of ${limit} ${noun} used${period}.`;
}

const STATUS_BY_CODE: Record<(typeof PLAN_BLOCKED_CODES)[number], PlanBlockedStatus> = {
  TRIAL_EXPIRED: "trial_expired",
  PAYMENT_DUE: "past_due",
  PLAN_CANCELED: "canceled",
};

/**
 * The blocked status a refusal names: the server's `detail.status` when it is
 * one of the four, otherwise the status its code stands for. Null for any
 * other error.
 */
export function planBlockedStatusFromError(err: unknown): PlanBlockedStatus | null {
  if (!isPlanBlockedError(err)) return null;
  const sent = err.detail?.status;
  if (typeof sent === "string" && isPlanBlockedStatus(sent)) return sent;
  return STATUS_BY_CODE[err.code as keyof typeof STATUS_BY_CODE];
}
