"use client";

import { useCampaignMediaItems } from "@/hooks/useCampaignMedia";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { isRemovedVideo } from "@/lib/videoAssets";
import type { ReadyLineMedia } from "@/lib/readyLine";

/** One tray item as the ready line and the publish bar chip read it. */
export interface PostMediaInfo extends ReadyLineMedia {
  id: string;
  src: string | null;
  alt: string | null;
}

/**
 * Looks up the Campaign's tray items by id (images and videos), from the
 * queries the Media tray already keeps, so the ready line can name a video's
 * length and the publish bar can show each post's first item.
 */
export function usePostMediaLookup(campaignId: string): (id: string) => PostMediaInfo | undefined {
  const { data: images } = useCampaignMediaItems(campaignId);
  const { data: videos } = useCampaignVideos(campaignId);
  const byId = new Map<string, PostMediaInfo>();
  for (const item of images?.items ?? []) {
    byId.set(item.id, { id: item.id, kind: "image", src: item.url, alt: item.alt, ready: true });
  }
  for (const video of videos?.items ?? []) {
    byId.set(video.id, {
      id: video.id,
      kind: "video",
      src: null,
      alt: video.filename,
      durationSeconds: video.metadata?.duration_seconds ?? null,
      // A deleted video (Story 36-9) is not on its way: the backend says why the post cannot go out.
      ready: video.status === "ready" || isRemovedVideo(video),
      removed: isRemovedVideo(video),
    });
  }
  return (id: string) => byId.get(id);
}
