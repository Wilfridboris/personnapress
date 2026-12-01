"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { campaignVideosApi } from "@/lib/api";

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

/** Cancel a pending upload or remove a video. */
export function useDeleteCampaignVideo(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (itemId: string) => campaignVideosApi.remove(campaignId, itemId),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: campaignVideosKey(campaignId) });
    },
  });
}
