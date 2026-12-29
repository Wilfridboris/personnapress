"use client";

import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { campaignsApi } from "@/lib/api";
import { campaignPollDelay, campaignState } from "@/lib/campaignFollow";
import type { SaveTracker } from "@/lib/saveTracker";
import type { Campaign } from "@/lib/types";

/** One read, with the Campaign that was on the page when it started. */
interface CampaignRead {
  fresh: Campaign;
  shown: Campaign;
}

/** While a question about what is out stands open: a post can go out under it. */
const CLOSELY_MS = 2_000;

export interface FollowedCampaign {
  /** The newer Campaign, while text that was refused keeps it from the page. */
  held: Campaign | null;
  /** The newest state known: the last read, or what the page has. */
  latest: Campaign;
  /** Reads the Campaign now. What is known already when that fails. */
  look: () => Promise<Campaign>;
}

/**
 * Keeps an open Campaign page true: reads the Campaign when the time of its
 * posts or its Blog comes, while something is being published, and when the
 * person comes back to the tab. Nothing runs or waits: no reads by the clock.
 *
 * `onChanged` runs when it stands somewhere else by now, at most once per
 * read, and only when all text on the page is saved: the new state can close
 * an editor. `closely` reads every two seconds, for as long as it is on.
 */
export function useFollowCampaign(
  campaign: Campaign,
  tracker: SaveTracker,
  onChanged: () => void,
  closely = false,
): FollowedCampaign {
  const queryClient = useQueryClient();
  const { data: read, dataUpdatedAt } = useQuery<CampaignRead | null>({
    queryKey: ["campaign-state", campaign.id],
    queryFn: async () => ({ fresh: await campaignsApi.get(campaign.id), shown: campaign }),
    // The page came with the Campaign: the first read is not due yet.
    initialData: null,
    staleTime: Infinity,
    gcTime: 0,
    refetchInterval: () => (closely ? CLOSELY_MS : campaignPollDelay(campaign)),
    refetchOnWindowFocus: "always",
    // `shown` is compared by identity.
    structuralSharing: false,
    retry: 1,
  });
  const saves = useSyncExternalStore(tracker.subscribe, tracker.getSummary, tracker.getSummary);

  // The page got a newer Campaign since the read started: the read says nothing about it.
  const latest = read && read.shown === campaign ? read.fresh : campaign;
  const changed = campaignState(latest) !== campaignState(campaign);

  const look = useCallback(async () => {
    try {
      const fresh = await campaignsApi.get(campaign.id);
      queryClient.setQueryData<CampaignRead>(["campaign-state", campaign.id], { fresh, shown: campaign });
      return fresh;
    } catch {
      return latest;
    }
  }, [campaign, latest, queryClient]);

  const onChangedRef = useRef(onChanged);
  useEffect(() => {
    onChangedRef.current = onChanged;
  });
  useEffect(() => {
    if (changed && !saves.unsaved) onChangedRef.current();
  }, [changed, saves.unsaved, dataUpdatedAt]);

  return { held: changed && saves.status === "error" ? latest : null, latest, look };
}
