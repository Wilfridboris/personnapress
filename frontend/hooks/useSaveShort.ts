"use client";

import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { campaignMediaApi } from "@/lib/api";
import { postFormatsKey, useWritePostState } from "@/hooks/useCampaignPostFormats";
import { inPostQueue } from "@/lib/postQueue";
import { shortContent } from "@/lib/shortPost";
import type { CampaignPostFormatState, ShortContent } from "@/lib/types";

/** What changes on a Short; `caption` is its description. Only the fields given are sent. */
export type ShortChanges = Partial<Omit<ShortContent, "slides">>;

/**
 * Saves texts or choices of the YouTube Short, in turn with its other saves.
 * The video is not sent, so it stays as the server has it.
 */
export function useSaveShort(campaignId: string) {
  const queryClient = useQueryClient();
  const writeState = useWritePostState(campaignId);
  return useCallback(
    (changes: ShortChanges): Promise<CampaignPostFormatState> =>
      inPostQueue(campaignId, "youtube", async (signal) => {
        const now = queryClient
          .getQueryData<{ posts: CampaignPostFormatState[] }>(postFormatsKey(campaignId))
          ?.posts.find((post) => post.platform === "youtube");
        // Asked twice, for example by leaving two fields quickly: the save before this one brought it.
        if (now?.content) {
          const content = shortContent(now);
          if ((Object.keys(changes) as (keyof ShortChanges)[]).every((key) => changes[key] === content[key])) return now;
        }
        const saved = await campaignMediaApi.setSelection(campaignId, "youtube", changes, { signal });
        if (!signal.aborted) writeState(saved);
        return saved;
      }).catch((err: unknown) => {
        // The server may have it all the same: show what is true.
        void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
        throw err;
      }),
    [campaignId, queryClient, writeState],
  );
}
