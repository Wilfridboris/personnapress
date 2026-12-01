/**
 * Shared app route helpers.
 *
 * A helper returns null for a route that does not exist yet, so a link is
 * rendered only when its page is there (nothing 404s meanwhile).
 */

/** The Campaign page; `jobId` opens it with the generation overlay for that job. */
export function campaignHref(campaignId: string, jobId?: string | null): string {
  const base = `/campaigns/${encodeURIComponent(campaignId)}`;
  return jobId ? `${base}?job_id=${encodeURIComponent(jobId)}` : base;
}

/**
 * True: the Clips area pages exist (Story 31.12, `app/(app)/clients/[id]/clips/`).
 * Kept as a switch so a link helper can be turned off again without touching callers.
 */
export const CLIPS_ROUTES_AVAILABLE = true;

/** The Clips library of a Client (Story 31.12), or null when the Clips area is turned off. */
export function clipsLibraryHref(clientId: string, available: boolean = CLIPS_ROUTES_AVAILABLE): string | null {
  if (!available) return null;
  return `/clients/${encodeURIComponent(clientId)}/clips`;
}

/** A recording in the Clips area, or null while that page does not exist. */
export function clipsRecordingHref(
  clientId: string,
  recordingId: string,
  available: boolean = CLIPS_ROUTES_AVAILABLE,
): string | null {
  if (!available) return null;
  return `/clients/${encodeURIComponent(clientId)}/clips/${encodeURIComponent(recordingId)}`;
}
