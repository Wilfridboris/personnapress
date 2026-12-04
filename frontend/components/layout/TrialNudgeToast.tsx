"use client";

import { useEffect } from "react";
import { useTrialDaysRemaining } from "@/hooks/useSubscription";
import { useUIStore } from "@/lib/stores/useUIStore";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";

/**
 * localStorage key holding the last reminder as "date|bucket", for example
 * "2026-12-03|days". The subscription data this component reads carries no
 * user id, so the key is per browser, not per user.
 */
export const TRIAL_NUDGE_STORAGE_KEY = "trial_nudge_last_shown";

/** "days": some trial days left. "ended": the trial is over (more urgent). */
type TrialNudgeBucket = "days" | "ended";

/** The reminder shows from this many days left. */
const TRIAL_NUDGE_DAYS = 4;

/** Today's local calendar date, "YYYY-MM-DD". */
function todayKey(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function trialNudgeMessage(daysRemaining: number): string {
  if (daysRemaining <= 0) return "Your trial has ended. Subscribe to keep publishing.";
  if (daysRemaining === 1) return "1 day left on your trial. Subscribe now to avoid interruption.";
  return `${daysRemaining} days left on your trial. Subscribe to keep publishing.`;
}

/**
 * True when today's reminder already went out. A "days" reminder earlier
 * today does not block the "ended" one: that change is worth showing.
 */
function shownToday(today: string, bucket: TrialNudgeBucket): boolean {
  let record: string | null = null;
  try {
    record = localStorage.getItem(TRIAL_NUDGE_STORAGE_KEY);
  } catch {
    return false;
  }
  if (!record) return false;
  const [date, shownBucket] = record.split("|");
  if (date !== today) return false;
  return !(bucket === "ended" && shownBucket !== "ended");
}

function markShown(today: string, bucket: TrialNudgeBucket): void {
  try {
    localStorage.setItem(TRIAL_NUDGE_STORAGE_KEY, `${today}|${bucket}`);
  } catch {
    // Storage blocked: the reminder may show again on the next load.
  }
}

/**
 * Renders nothing. When the trial has 4 days or fewer left, shows one info
 * toast with a "See plans" action, at most once per calendar day (and once
 * more the day the trial ends). The "trial has ended" toast stays until it is
 * dismissed.
 */
export function TrialNudgeToast() {
  const daysRemaining = useTrialDaysRemaining();
  const addToast = useUIStore((s) => s.addToast);

  useEffect(() => {
    if (daysRemaining === null || daysRemaining > TRIAL_NUDGE_DAYS) return;
    const today = todayKey();
    const bucket: TrialNudgeBucket = daysRemaining <= 0 ? "ended" : "days";
    if (shownToday(today, bucket)) return;
    const id = addToast(trialNudgeMessage(daysRemaining), "info", {
      action: { label: "See plans", href: CHOOSE_PLAN_HREF },
      ...(bucket === "ended" ? { duration: null } : {}),
    });
    if (id) markShown(today, bucket);
  }, [daysRemaining, addToast]);

  return null;
}
