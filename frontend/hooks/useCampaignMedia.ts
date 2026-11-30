"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { campaignMediaApi } from "@/lib/api";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import type { CampaignPostFormatState, MediaSelectionItem } from "@/lib/types";

/**
 * Client-side upload pre-check limits. They mirror the backend image upload
 * rules so obviously bad files skip the network call; the server remains the
 * authority and its 400 messages are still shown when it rejects a file.
 */
export const MEDIA_UPLOAD_MAX_BYTES = 5 * 1024 * 1024;
export const MEDIA_UPLOAD_EXTENSIONS: readonly string[] = [".png", ".jpg", ".jpeg", ".webp"];

export const campaignMediaKey = (campaignId: string) => ["campaign-media-items", campaignId] as const;

/** The Campaign media pool (Story 28.2). */
export function useCampaignMediaItems(campaignId: string, enabled = true) {
  return useQuery({
    queryKey: campaignMediaKey(campaignId),
    queryFn: () => campaignMediaApi.list(campaignId),
    enabled: enabled && !!campaignId,
    staleTime: 30_000,
  });
}

export function useUploadCampaignMedia(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ file, alt }: { file: File; alt?: string }) =>
      campaignMediaApi.upload(campaignId, file, alt),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
    },
  });
}

/** Remove an image from the pool; the server also strips it from unpublished posts. */
export function useDeleteCampaignMedia(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (mediaItemId: string) => campaignMediaApi.remove(campaignId, mediaItemId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
      queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
    },
  });
}

/**
 * Save one post's ordered media selection. The response is the updated leg
 * state, written straight into the post-formats cache so the shown order is
 * the saved order, then the query is revalidated.
 */
export function useSetMediaSelection(campaignId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      platform,
      items,
      caption,
      shareToFeed,
    }: {
      platform: string;
      items: MediaSelectionItem[];
      caption?: string;
      /** Reel legs only (Story 29.4): also show the Reel in the Feed. */
      shareToFeed?: boolean;
    }) =>
      campaignMediaApi.setSelection(campaignId, platform, {
        items,
        ...(caption !== undefined ? { caption } : {}),
        ...(shareToFeed !== undefined ? { share_to_feed: shareToFeed } : {}),
      }),
    onSuccess: (state: CampaignPostFormatState) => {
      queryClient.setQueryData<{ posts: CampaignPostFormatState[] } | undefined>(
        postFormatsKey(campaignId),
        (prev) =>
          prev
            ? { posts: prev.posts.map((p) => (p.platform === state.platform ? state : p)) }
            : prev,
      );
      queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
    },
  });
}
