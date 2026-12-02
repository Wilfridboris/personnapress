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
