/** The result a platform gets when it never answered: the post may be live. */
export const OUTCOME_UNKNOWN = "outcome_unknown";

/** The per-platform results of a publish job; only string values are kept. */
export function parseJobResults(raw: string | null | undefined): Record<string, string> {
  try {
    const parsed: unknown = JSON.parse(raw ?? "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    return Object.fromEntries(
      Object.entries(parsed as Record<string, unknown>).filter(
        (entry): entry is [string, string] => typeof entry[1] === "string",
      ),
    );
  } catch {
    return {};
  }
}

/**
 * True while a publish of this campaign is running, or was cut off and the
 * server has not closed it yet. The newest job can also be one that only found
 * the other run still holding the posts ("already_publishing").
 */
export function isPublishJobOpen(job: { status: string; error_details: string | null } | null | undefined): boolean {
  if (!job) return false;
  if (job.status === "pending" || job.status === "in_progress") return true;
  if (job.status !== "failed" || !job.error_details) return false;
  try {
    const values = Object.values(JSON.parse(job.error_details) as Record<string, unknown>);
    return values.length > 0 && values.every((v) => v === "already_publishing");
  } catch {
    return false;
  }
}

/**
 * True while a post of this Campaign is being sent. Once new times were saved
 * meanwhile, the newest job is one that waits: then only the list says it.
 */
export function isBeingSent(campaign: {
  publish_job?: { status: string; error_details: string | null } | null;
  publishing_platforms?: string[];
}): boolean {
  return isPublishJobOpen(campaign.publish_job) || !!campaign.publishing_platforms?.length;
}
