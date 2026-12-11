"use client";

import { useCallback, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { APIError, campaignMediaApi, campaignsApi } from "@/lib/api";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import {
  contentFieldErrors,
  draftChanges,
  limitErrors,
  pollDuration,
  pruneSentDraft,
  reindexErrors,
  selectionItems,
  type FieldErrors,
  type PostDraft,
} from "@/lib/postDrafts";
import type { CampaignPostFormatState, PollContent } from "@/lib/types";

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

/**
 * Unsaved edits to each post's format text (s21): the media format caption,
 * per-item alt text, Thread parts and Poll choices. Each post's changes
 * autosave (s22) through `savePlatform`; a refused save keeps the draft and
 * places its messages at the fields.
 */
/** A list field taken out by the edit: its error goes and the later errors move up. */
export interface RemovedField {
  prefix: "part" | "choice";
  index: number;
}

export function usePostFormatDrafts(
  campaignId: string,
  states: CampaignPostFormatState[],
  /** Told each saved post's new state (its `campaign_status` shows a return to review). */
  onSaved?: (state: CampaignPostFormatState) => void,
) {
  const queryClient = useQueryClient();
  const writeState = useWritePostState(campaignId);
  const [drafts, setDrafts] = useState<Record<string, PostDraft>>({});
  const [errors, setErrors] = useState<Record<string, FieldErrors>>({});

  // A format change drops that post's draft: its fields belong to the old format.
  const formats: Record<string, string> = Object.fromEntries(states.map((s) => [s.platform, s.post_format]));
  const [seenFormats, setSeenFormats] = useState(formats);
  const changed = Object.keys(formats).filter(
    (platform) => seenFormats[platform] !== undefined && seenFormats[platform] !== formats[platform],
  );
  if (changed.length > 0 || Object.keys(formats).some((p) => seenFormats[p] === undefined)) {
    setSeenFormats(formats);
    if (changed.length > 0) {
      const drop = <T,>(record: Record<string, T>) =>
        Object.fromEntries(Object.entries(record).filter(([platform]) => !changed.includes(platform)));
      setDrafts(drop);
      setErrors(drop);
    }
  }

  const update = useCallback((platform: string, patch: PostDraft, field?: string, removed?: RemovedField) => {
    setDrafts((prev) => ({ ...prev, [platform]: { ...prev[platform], ...patch } }));
    setErrors((prev) => {
      const current = prev[platform];
      if (!current) return prev;
      const next = { ...(removed ? reindexErrors(current, removed.prefix, removed.index) : current) };
      if (field) delete next[field];
      delete next.general;
      return { ...prev, [platform]: next };
    });
  }, []);

  const pending = states
    .filter((state) => state.included !== false && !state.locked)
    .map((state) => ({ state, changes: draftChanges(state, drafts[state.platform]) }))
    .filter((entry): entry is { state: CampaignPostFormatState; changes: PostDraft } => entry.changes !== null);

  async function saveOne(state: CampaignPostFormatState, changes: PostDraft): Promise<FieldErrors | null> {
    const found = limitErrors(state, changes);
    if (Object.keys(found).length > 0) return found;
    try {
      let saved: CampaignPostFormatState;
      if (changes.thread) {
        saved = await campaignsApi.setPostContent(campaignId, state.platform, {
          posts: changes.thread.map((text) => ({ text })),
        });
      } else if (changes.poll) {
        // The duration is not edited here: keep the saved one, else the platform default.
        const duration = pollDuration(state);
        saved = await campaignsApi.setPostContent(campaignId, state.platform, {
          question: changes.poll.question,
          options: changes.poll.options,
          ...(duration !== undefined ? { duration_minutes: duration } : {}),
        } as PollContent);
      } else {
        // The order comes from the cache at send time, so a Move or Remove
        // saved while this draft waited is never reverted.
        const latest =
          queryClient
            .getQueryData<{ posts: CampaignPostFormatState[] }>(postFormatsKey(campaignId))
            ?.posts.find((p) => p.platform === state.platform) ?? state;
        saved = await campaignMediaApi.setSelection(campaignId, state.platform, {
          items: selectionItems(latest, latest.media_refs ?? [], changes.slides ?? {}),
          ...(changes.caption !== undefined ? { caption: changes.caption } : {}),
        });
      }
      writeState(saved);
      onSaved?.(saved);
      // Drop only what was sent, and only while it still holds the sent value.
      setDrafts((prev) => {
        const next = { ...prev };
        const left = pruneSentDraft(prev[state.platform], changes);
        if (left) next[state.platform] = left;
        else delete next[state.platform];
        return next;
      });
      return null;
    } catch (err) {
      const messages = err instanceof APIError && Array.isArray(err.detail?.messages)
        ? (err.detail.messages as unknown[]).filter((m): m is string => typeof m === "string")
        : [];
      if (messages.length > 0 && (changes.thread || changes.poll)) return contentFieldErrors(messages, changes);
      const message = err instanceof APIError ? err.message : "This post could not be saved. Try again.";
      return changes.caption !== undefined ? { caption: message } : { general: message };
    }
  }

  /** Saves every changed post; true when all of them saved. */
  async function saveAll(): Promise<boolean> {
    const results = await Promise.all(pending.map(async ({ state, changes }) => [state.platform, await saveOne(state, changes)] as const));
    setErrors((prev) => {
      const next = { ...prev };
      for (const [platform, found] of results) {
        if (found) next[platform] = found;
        else delete next[platform];
      }
      return next;
    });
    return results.every(([, found]) => found === null);
  }

  /** Saves one post's changes; true when saved or nothing was waiting. */
  async function savePlatform(platform: string): Promise<boolean> {
    const entry = pending.find(({ state }) => state.platform === platform);
    if (!entry) return true;
    const found = await saveOne(entry.state, entry.changes);
    setErrors((prev) => {
      const next = { ...prev };
      if (found) next[platform] = found;
      else delete next[platform];
      return next;
    });
    return found === null;
  }

  return {
    drafts,
    errors,
    update,
    isDirty: pending.length > 0,
    /** The platforms whose draft changes anything for their current format. */
    dirtyPlatforms: pending.map(({ state }) => state.platform),
    saveAll,
    savePlatform,
  };
}
