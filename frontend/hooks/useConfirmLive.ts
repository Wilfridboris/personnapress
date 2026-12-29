"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import { campaignsApi, APIError } from "@/lib/api";
import { platformName, postToastKey } from "@/lib/publishReadiness";
import { useUIStore } from "@/lib/stores/useUIStore";

export interface ConfirmLiveOptions {
  campaignId: string;
  /** The Campaign's `unknown_result_platforms`; an older server sends none. */
  unknownPlatforms: string[] | undefined;
  /** The choice is about to leave the page: move the focus to what stays. */
  onLeaving?: (platform: string) => void;
  /** The server's state changed: refresh the Campaign and everything that lists it. */
  onChanged?: () => void;
}

export interface ConfirmLive {
  /** Platforms that wait for the person's answer. */
  unknown: string[];
  /** Platforms the person said are live, on this page. */
  confirmed: string[];
  confirming: Readonly<Record<string, boolean>>;
  confirm: (platform: string) => Promise<void>;
}

/**
 * "It is live": the person looked at the platform and found the post whose
 * result PersonPress never got. Nothing is sent to the platform.
 */
export function useConfirmLive({
  campaignId,
  unknownPlatforms = [],
  onLeaving,
  onChanged,
}: ConfirmLiveOptions): ConfirmLive {
  const addToast = useUIStore((s) => s.addToast);
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState<Record<string, boolean>>({});
  const [confirmed, setConfirmed] = useState<string[]>([]);
  // A platform that comes back to the list has a new unknown result.
  const key = unknownPlatforms.join(",");
  const [seenKey, setSeenKey] = useState(key);
  if (seenKey !== key) {
    const before = seenKey.split(",");
    setSeenKey(key);
    setConfirmed((prev) => prev.filter((p) => before.includes(p) || !unknownPlatforms.includes(p)));
  }
  const callbacks = useRef({ onLeaving, onChanged });
  useEffect(() => {
    callbacks.current = { onLeaving, onChanged };
  });

  const confirm = useCallback(
    async (platform: string) => {
      const about = [postToastKey(campaignId, platform)];
      setConfirming((prev) => ({ ...prev, [platform]: true }));
      try {
        const { campaign_status } = await campaignsApi.confirmLive(campaignId, platform);
        // The post reads Published before its choices go away.
        await queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
        callbacks.current.onLeaving?.(platform);
        setConfirmed((prev) => [...prev.filter((p) => p !== platform), platform]);
        addToast(
          `The ${platformName(platform)} post is marked as live.${
            campaign_status === "published" ? " This Campaign is published." : ""
          }`,
          "success",
          { about },
        );
        callbacks.current.onChanged?.();
      } catch (err) {
        addToast(err instanceof APIError ? err.message : "This could not be saved. Try again.", "error", { about });
        // Refused for what is true now: show that.
        if (err instanceof APIError && err.status === 409) {
          callbacks.current.onLeaving?.(platform);
          void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
          callbacks.current.onChanged?.();
        }
      } finally {
        setConfirming((prev) => ({ ...prev, [platform]: false }));
      }
    },
    [campaignId, addToast, queryClient],
  );

  return { unknown: unknownPlatforms.filter((p) => !confirmed.includes(p)), confirmed, confirming, confirm };
}
