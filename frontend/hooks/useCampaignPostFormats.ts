"use client";

import { useCallback } from "react";
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { campaignsApi } from "@/lib/api";
import type { CampaignPostFormatState, PostFormat } from "@/lib/types";
import { videoPublishRefetchInterval } from "@/lib/videoPublish";

export const postFormatsKey = (campaignId: string) => ["campaign-post-formats", campaignId] as const;

/** The Campaign's posts as the server has them now, for a save that must not send back old data. */
export const readPostFormats = (queryClient: QueryClient, campaignId: string) =>
  queryClient.fetchQuery({
    queryKey: postFormatsKey(campaignId),
    queryFn: () => campaignsApi.getPostFormats(campaignId),
    staleTime: 0,
  });

/** The platform's state written into the post-formats cache, then revalidated. */
export function useWritePostState(campaignId: string) {
  const queryClient = useQueryClient();
  return useCallback(
    (state: CampaignPostFormatState) => {
      queryClient.setQueryData<{ posts: CampaignPostFormatState[] }>(postFormatsKey(campaignId), (prev) =>
        prev ? { ...prev, posts: prev.posts.map((p) => (p.platform === state.platform ? state : p)) } : prev,
      );
      void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
    },
    [queryClient, campaignId],
  );
}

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

/**
 * Add a connected platform to the Campaign, or remove it (s20). The answer is
 * the platform's new state, written into the cache at once so the card
 * expands or collapses without waiting for a refetch.
 */
export function useSetPostInclusion(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ platform, included }: { platform: string; included: boolean }) =>
      campaignsApi.setPostInclusion(campaignId, platform, included),
    onSuccess: (state) => {
      queryClient.setQueryData<{ posts: CampaignPostFormatState[] }>(postFormatsKey(campaignId), (prev) =>
        prev ? { ...prev, posts: prev.posts.map((p) => (p.platform === state.platform ? state : p)) } : prev,
      );
      queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
      queryClient.invalidateQueries({ queryKey: ["campaign", campaignId] });
    },
  });
}
