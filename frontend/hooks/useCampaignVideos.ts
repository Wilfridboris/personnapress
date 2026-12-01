"use client";

import { type QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { campaignVideosApi } from "@/lib/api";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";

export const campaignVideosKey = (campaignId: string) => ["campaign-videos", campaignId] as const;

/** The Campaign's videos, the upload rules, and the connected video formats (Story 29.2). */
export function useCampaignVideos(campaignId: string, enabled = true) {
  return useQuery({
    queryKey: campaignVideosKey(campaignId),
    queryFn: () => campaignVideosApi.list(campaignId),
    enabled: enabled && !!campaignId,
    staleTime: 30_000,
  });
}

/**
 * Refetch everything a video change can affect (Epic 29 retro FN-7): the
 * video list, the post formats (the server strips a removed video from
 * unpublished posts, which changes their media and readiness) and the media
 * pool.
 */
export function invalidateCampaignVideoState(queryClient: QueryClient, campaignId: string) {
  queryClient.invalidateQueries({ queryKey: campaignVideosKey(campaignId) });
  queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
  queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
}

/** Cancel a pending upload or remove a video. */
export function useDeleteCampaignVideo(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (itemId: string) => campaignVideosApi.remove(campaignId, itemId),
    onSettled: () => {
      invalidateCampaignVideoState(queryClient, campaignId);
    },
  });
}
