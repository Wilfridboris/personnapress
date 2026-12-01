import type { CampaignPostFormatState } from "@/lib/types";

/** Poll cadence while a video leg is uploading or processing (Story 29.3). */
export const VIDEO_PUBLISH_POLL_MS = 10_000;

/** True when any leg is still uploading or processing: the only time the post-formats query polls. */
export function hasVideoPublishInFlight(posts: CampaignPostFormatState[] | undefined): boolean {
  return (posts ?? []).some((post) => post.publish_activity?.in_flight === true);
}

/** The post-formats query's refetch interval: poll while in flight, stop at every terminal state. */
export function videoPublishRefetchInterval(data: { posts: CampaignPostFormatState[] } | undefined): number | false {
  return hasVideoPublishInFlight(data?.posts) ? VIDEO_PUBLISH_POLL_MS : false;
}
