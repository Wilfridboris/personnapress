"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { APIError, campaignMediaApi, campaignsApi, campaignVideosApi } from "@/lib/api";
import { campaignMediaKey, useDeleteCampaignMedia } from "@/hooks/useCampaignMedia";
import { invalidateCampaignVideoState, useDeleteCampaignVideo } from "@/hooks/useCampaignVideos";
import { postFormatsKey, readPostFormats } from "@/hooks/useCampaignPostFormats";
import type { TrayItem } from "@/lib/mediaTray";
import { COVER_REMOVED, lostCover, publicAlt } from "@/lib/videoCover";
import type { CampaignStatus } from "@/lib/types";

const messageOf = (err: unknown, fallback: string) => (err instanceof APIError ? err.message : fallback);

export const FEATURED_ALT_HALF_SAVED = "Alt text saved on the image, but not on the featured image. Try again.";

/** The pool PATCH worked and the featured image PATCH did not. */
class FeaturedAltError extends Error {
  constructor() {
    super(FEATURED_ALT_HALF_SAVED);
  }
}

interface ActionOptions {
  campaignId: string;
  onFeaturedChange: (url: string, alt: string | null) => void;
  onRegenCount: (count: number) => void;
  announce: (message: string) => void;
  /**
   * A change the posts may use was saved (s24), with the Campaign status the
   * server returned, or null when the answer had none (the page reads it).
   */
  onCampaignChanged?: (campaignStatus: CampaignStatus | null) => void;
}

/** The tray's item actions and "Generate image" (Stories 34-18 and 34-19). */
export function useMediaTrayActions({
  campaignId,
  onFeaturedChange,
  onRegenCount,
  announce,
  onCampaignChanged,
}: ActionOptions) {
  const queryClient = useQueryClient();
  const router = useRouter();
  const deleteImage = useDeleteCampaignMedia(campaignId);
  const deleteVideo = useDeleteCampaignVideo(campaignId);
  const [actionError, setActionError] = useState<string | null>(null);
  /** What an action did to the posts besides what was asked, until it is dismissed. */
  const [notice, setNotice] = useState<string | null>(null);
  const readPosts = () => readPostFormats(queryClient, campaignId).then(({ posts }) => posts, () => []);

  const refreshPool = () => queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
  /** The featured image changed: readiness, the Campaign and its lists read it. */
  const refreshFeatured = () => {
    void refreshPool();
    void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
    void queryClient.invalidateQueries({ queryKey: ["campaign", campaignId] });
    void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
    router.refresh();
  };
  // The alt text already saved on a pool item while the featured PATCH
  // failed, so a retry with the same text redoes only the missing part.
  const poolAltSaved = useRef<{ key: string; alt: string } | null>(null);

  const generate = useMutation({
    mutationFn: () => campaignsApi.regenerateImage(campaignId),
    onMutate: () => {
      setActionError(null);
      announce("Generating an image.");
    },
    onSuccess: (result) => {
      onFeaturedChange(result.image_url, result.image_alt);
      onRegenCount(result.image_regen_count);
      announce("Image generated. It is the featured image.");
      onCampaignChanged?.(null);
    },
    onError: (err) => {
      const message = messageOf(err, "The image could not be generated. Try again.");
      setActionError(message);
      announce(message);
    },
    onSettled: () => {
      refreshFeatured();
      void queryClient.invalidateQueries({ queryKey: ["subscription"] });
    },
  });

  const makeFeatured = useMutation({
    mutationFn: (item: TrayItem) =>
      campaignsApi.patchImage(campaignId, { image_url: item.url ?? "", image_alt: publicAlt(item.alt) }),
    onMutate: () => setActionError(null),
    onSuccess: (result) => {
      if (result.image_url) onFeaturedChange(result.image_url, result.image_alt);
      announce(result.image_alt?.trim() ? "Featured image changed." : "Featured image changed. Add alt text for it.");
      onCampaignChanged?.(null);
    },
    onError: (err) => {
      const message = messageOf(err, "The featured image could not change. Try again.");
      setActionError(message);
      announce(message);
    },
    onSettled: (result) => (result ? refreshFeatured() : void refreshPool()),
  });

  /** Saves to the pool item and, for the featured image, to the Campaign's image_alt too. */
  const saveAlt = useMutation({
    mutationFn: async ({ item, alt }: { item: TrayItem; alt: string }) => {
      const saved = poolAltSaved.current;
      const poolDone = !!saved && saved.key === item.key && saved.alt === alt;
      // The pool PATCH answers with the Campaign status (s24).
      let status: CampaignStatus | null = null;
      if (item.id && !poolDone) {
        const saved = await campaignMediaApi.patchAlt(campaignId, item.id, alt);
        status = saved?.campaign_status ?? null;
      }
      poolAltSaved.current = null;
      if (item.featured && item.url) {
        try {
          const result = await campaignsApi.patchImage(campaignId, { image_alt: alt.trim() });
          // The featured image PATCH has no status: the page reads it.
          return { featured: result, status: null };
        } catch {
          if (item.id) {
            poolAltSaved.current = { key: item.key, alt };
            throw new FeaturedAltError();
          }
          throw new Error("The alt text could not be saved. Try again.");
        }
      }
      return { featured: null, status };
    },
    onSuccess: ({ featured, status }) => {
      if (featured?.image_url) onFeaturedChange(featured.image_url, featured.image_alt);
      announce("Alt text saved.");
      onCampaignChanged?.(status);
    },
    onSettled: () => void refreshPool(),
  });

  /** Removes an image or video; the server strips it from unpublished posts. */
  const remove = useMutation({
    mutationFn: (item: TrayItem) => {
      if (!item.id) return Promise.resolve();
      return item.kind === "video" ? deleteVideo.mutateAsync(item.id) : deleteImage.mutateAsync(item.id);
    },
    onSuccess: (_data, item) => {
      announce(item.kind === "video" ? "Video removed." : "Image removed.");
      // The delete answers 204: the page reads the Campaign status.
      onCampaignChanged?.(null);
    },
  });

  /** Retry on a video upload the server holds but never checked. */
  const check = useMutation({
    mutationFn: async (item: TrayItem) => {
      // Never send an empty id: only a listed video can be checked.
      if (!item.id) throw new Error("We could not check the uploaded video. Try again in a moment.");
      // The upload may replace a video, and a cover belongs to its own video.
      const before = await readPosts();
      await campaignVideosApi.confirm(campaignId, item.id);
      const after = await readPosts();
      return before.some((leg) => lostCover(leg, after.find((post) => post.platform === leg.platform)));
    },
    onMutate: (item) => {
      setActionError(null);
      setNotice(null);
      announce(`Checking ${item.filename ?? "the video"}.`);
    },
    onSuccess: (coverLost, item) => {
      if (coverLost) setNotice(COVER_REMOVED);
      announce(`${item.filename ?? "The video"} uploaded.${coverLost ? ` ${COVER_REMOVED}` : ""}`);
      // The upload may have replaced a video the posts use.
      onCampaignChanged?.(null);
    },
    onError: (err) => {
      const message =
        err instanceof APIError || err instanceof Error
          ? err.message
          : "We could not check the uploaded video. Try again in a moment.";
      setActionError(message);
      announce(message);
    },
    onSettled: () => invalidateCampaignVideoState(queryClient, campaignId),
  });

  return {
    generate,
    makeFeatured,
    saveAlt,
    remove,
    check,
    actionError,
    notice,
    clearNotice: () => setNotice(null),
  };
}
