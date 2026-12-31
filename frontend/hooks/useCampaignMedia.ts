"use client";

import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { campaignMediaApi } from "@/lib/api";
import { postFormatsKey, readPostFormats, useWritePostState } from "@/hooks/useCampaignPostFormats";
import { inPostQueue } from "@/lib/postQueue";
import type { CampaignPostFormatState, MediaItem, MediaSelectionItem, TrialReelChoice } from "@/lib/types";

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
    onSuccess: (item) => {
      // Known at once, so a post that uses it never shows a gap until the list is read again.
      queryClient.setQueryData<{ items: MediaItem[] } | undefined>(campaignMediaKey(campaignId), (prev) =>
        prev && !prev.items.some((i) => i.id === item.id) ? { ...prev, items: [...prev.items, item] } : prev,
      );
      queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
    },
  });
}

/**
 * Removes images this page made that no post uses, read fresh first. Best
 * effort: one that cannot be checked or removed stays in Media.
 */
export async function removeUnusedImages(queryClient: QueryClient, campaignId: string, ids: string[]): Promise<void> {
  if (ids.length === 0) return;
  try {
    const { posts } = await readPostFormats(queryClient, campaignId);
    const unused = ids.filter(
      (id) => !posts.some((post) => post.cover_media_id === id || (post.media_refs ?? []).includes(id)),
    );
    if (unused.length === 0) return;
    await Promise.allSettled(unused.map((id) => campaignMediaApi.remove(campaignId, id)));
    await queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
  } catch {
    // Nothing is lost: the image only stays in Media.
  }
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
  const writeState = useWritePostState(campaignId);
  return useMutation({
    mutationFn: ({
      platform,
      items,
      caption,
      shareToFeed,
      coverMediaId,
      coverOffsetMs,
      trial,
    }: {
      platform: string;
      items: MediaSelectionItem[];
      caption?: string;
      /** Reel legs only (Story 29.4): also show the Reel in the Feed. */
      shareToFeed?: boolean;
      /** Story 36-8: the cover image; null removes it. Left out, it stays as it is. */
      coverMediaId?: string | null;
      /** The moment of the video the cover shows. Another cover without it clears the old one. */
      coverOffsetMs?: number | null;
      /** Instagram Reel only; null posts a normal Reel. */
      trial?: TrialReelChoice | null;
    }) => {
      const body = {
        items,
        ...(caption !== undefined ? { caption } : {}),
        ...(shareToFeed !== undefined ? { share_to_feed: shareToFeed } : {}),
        ...(coverMediaId !== undefined ? { cover_media_id: coverMediaId } : {}),
        ...(coverOffsetMs !== undefined ? { cover_offset_ms: coverOffsetMs } : {}),
        ...(trial !== undefined ? { trial } : {}),
      };
      if (platform !== "youtube") return campaignMediaApi.setSelection(campaignId, platform, body);
      // In turn with the Short's texts and choices, and known before the next one is sent.
      return inPostQueue(campaignId, platform, async (signal) => {
        const state = await campaignMediaApi.setSelection(campaignId, platform, body, { signal });
        if (!signal.aborted) writeState(state);
        return state;
      });
    },
    onError: (_err, { platform }) => {
      // The server may have it all the same: show what is true.
      if (platform === "youtube") void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
    },
    onSuccess: (state: CampaignPostFormatState, { platform }) => {
      // Written in its turn already.
      if (platform === "youtube") return;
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
