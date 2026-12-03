import { asUtcDate } from "@/lib/utcDate";
import type { RoadmapCampaignSummary } from "@/lib/types";

const DAY_ABBRS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTH_ABBRS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Mon 7 Dec", in local time. */
export function formatDayLabel(date: Date): string {
  return `${DAY_ABBRS[date.getDay()]} ${date.getDate()} ${MONTH_ABBRS[date.getMonth()]}`;
}

/** "10:00 AM", in local time. Built by hand so every runtime prints the same space. */
export function formatClockTime(date: Date): string {
  const hours = date.getHours();
  const minutes = String(date.getMinutes()).padStart(2, "0");
  return `${hours % 12 || 12}:${minutes} ${hours < 12 ? "AM" : "PM"}`;
}

/** The local calendar day of a date, as "YYYY-MM-DD". */
export function localDateKey(date: Date): string {
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${m}-${d}`;
}

/** A "YYYY-MM-DD" key back to local midnight of that day. */
export function dateFromKey(key: string): Date {
  const [y, m, d] = key.split("-").map(Number);
  return new Date(y, m - 1, d);
}

/** The local time of a post, or null when it has none. */
export function postTime(campaign: RoadmapCampaignSummary): Date | null {
  return campaign.scheduled_for ? asUtcDate(campaign.scheduled_for) : null;
}

/** Approve would schedule this post now (the server's waiting rule). */
export function isSchedulable(campaign: RoadmapCampaignSummary): boolean {
  return campaign.schedulable === true;
}

/** Up to 40 characters of text, with an ellipsis when it was cut. */
export function excerpt(text: string | null | undefined, max = 40): string {
  const clean = (text ?? "").replace(/\s+/g, " ").trim();
  if (clean.length <= max) return clean;
  return `${clean.slice(0, max).trimEnd()}…`;
}

/**
 * What tells a post apart in an accessible name: ", Tue 8 Dec 9:00 AM" when
 * it has a time, else ": " and an excerpt of its text, else "".
 */
export function postDescriptor(campaign: RoadmapCampaignSummary, text: string | null): string {
  const time = postTime(campaign);
  if (time) return `, ${formatDayLabel(time)} ${formatClockTime(time)}`;
  const short = excerpt(text);
  return short ? `: ${short}` : "";
}

/** The 7 local days of the plan week, Monday first. */
export function weekDays(weekStartDate: string | null): Date[] {
  const base = weekStartDate ? dateFromKey(weekStartDate) : mondayOfThisWeek();
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(base);
    d.setDate(base.getDate() + i);
    return d;
  });
}

function mondayOfThisWeek(): Date {
  const today = new Date();
  const day = today.getDay();
  const monday = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  monday.setDate(monday.getDate() + (day === 0 ? -6 : 1 - day));
  return monday;
}
