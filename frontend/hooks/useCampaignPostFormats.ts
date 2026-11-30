"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { campaignsApi } from "@/lib/api";
import type { PostFormat } from "@/lib/types";
import { videoPublishRefetchInterval } from "@/lib/videoPublish";

export const postFormatsKey = (campaignId: string) => ["campaign-post-formats", campaignId] as const;

export function useCampaignPostFormats(campaignId: string, enabled = true) {
  return useQuery({
    queryKey: postFormatsKey(campaignId),
    queryFn: () => campaignsApi.getPostFormats(campaignId),
    enabled: enabled && !!campaignId,
    staleTime: 30_000,
    // Poll only while a video leg is uploading or processing (Story 29.3): it
    // stops at every terminal state, and a read-only view with nothing in
    // flight never polls.
    refetchInterval: (query) => videoPublishRefetchInterval(query.state.data),
  });
}

/** Create the LinkedIn Document PDF again (Story 28.9); returns the leg state with its job_id. */
export function useRegenerateDocument(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ platform, redraft }: { platform: string; redraft: boolean }) =>
      campaignsApi.regenerateDocument(campaignId, platform, redraft),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
    },
  });
}

export function useSetCampaignPostFormat(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ platform, postFormat }: { platform: string; postFormat: PostFormat }) =>
      campaignsApi.setPostFormat(campaignId, platform, postFormat),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
    },
  });
}
