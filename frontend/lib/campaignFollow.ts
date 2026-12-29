/** What an open Campaign page asks the server, and when: whether its posts or its Blog went out. */
import { nextLookDelay, timeState } from "@/lib/articleSchedule";
import { isBeingSent } from "@/lib/publishJob";
import { onlyUnknownResults } from "@/lib/status";
import type { Campaign } from "@/lib/types";

/** A publish is running: its result can come any moment. */
const PUBLISHING_POLL_MS = 5_000;

/** How long to wait before asking again; false when nothing runs and nothing waits. */
export function campaignPollDelay(campaign: Campaign, now: number = Date.now()): number | false {
  if (isBeingSent(campaign)) return PUBLISHING_POLL_MS;
  // Held for review or rejected: nothing goes out, whatever its time says.
  if (campaign.status === "pending_approval" || campaign.status === "rejected") return false;
  // Once a run has ended, a time long past is only the record of it.
  const postsWait = campaign.status === "approved" || timeState(campaign.scheduled_at, now) !== "late";
  const delays = [postsWait ? campaign.scheduled_at : null, campaign.article_scheduled_at]
    .map((at) => nextLookDelay(at, now))
    .filter((delay): delay is number => delay !== false);
  return delays.length > 0 ? Math.min(...delays) : false;
}

/** Everything about where a Campaign stands, not its text, as one value to compare. */
export function campaignState(campaign: Campaign): string {
  const job = campaign.publish_job;
  return JSON.stringify([
    campaign.status,
    campaign.scheduled_at ?? null,
    campaign.scheduled_platforms ?? null,
    campaign.schedule_runs ?? [],
    campaign.article_id ?? null,
    campaign.article_status ?? null,
    campaign.article_scheduled_at ?? null,
    campaign.article_unscheduled_reason ?? null,
    campaign.with_blog ?? null,
    campaign.publishing_platforms ?? [],
    job ? [job.status, job.error_details ?? null, job.attempt_count ?? null] : null,
    campaign.published_platforms ?? [],
    campaign.unknown_result_platforms ?? [],
    campaign.failed_platforms ?? [],
    campaign.excluded_platforms ?? [],
    campaign.github_pr_url ?? null,
  ]);
}

/**
 * What happened to a schedule that could not be changed any more, because its
 * time had come. Null when nothing went out: the server's own reason stands then.
 */
export function tooLateText(campaign: Campaign, blogOnly: boolean): string | null {
  if (blogOnly) return campaign.article_status === "published" ? "The Blog is already published." : null;
  if (isBeingSent(campaign)) return "This Campaign is being published now.";
  switch (campaign.status) {
    case "published":
      return "This Campaign is already published.";
    case "partially_published":
      return "Part of this Campaign is already published. Each post says what happened.";
    case "failed":
      return onlyUnknownResults(campaign)
        ? "The posts were sent, and may be live. Check each one."
        : "Publishing started and failed. Each post says what went wrong.";
    default:
      return null;
  }
}
