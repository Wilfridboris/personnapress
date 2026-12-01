/**
 * Live caption settings shared by the caption editor and the player preview
 * (Story 31.8). The editor publishes its unsaved draft here so the preview
 * changes at once; the draft is dropped when the saved clip arrives.
 */
import type { ClipCaptions } from "./model";

export interface CaptionsStore {
  getDraft(clipId: string): ClipCaptions | undefined;
  setDraft(clipId: string, captions: ClipCaptions | undefined): void;
  subscribe(listener: () => void): () => void;
  /**
   * Run saves for one clip one at a time, in order. The queue lives here, not
   * in the editor, so a save flushed when the editor unmounts still runs
   * before the next editor's saves for that clip.
   */
  enqueue(clipId: string, task: () => Promise<void>): Promise<void>;
}

export function createCaptionsStore(): CaptionsStore {
  const drafts = new Map<string, ClipCaptions>();
  const listeners = new Set<() => void>();
  const queues = new Map<string, Promise<void>>();
  return {
    enqueue(clipId, task) {
      const settled = (queues.get(clipId) ?? Promise.resolve()).then(task).catch(() => {});
      queues.set(clipId, settled);
      void settled.then(() => {
        if (queues.get(clipId) === settled) queues.delete(clipId);
      });
      return settled;
    },
    getDraft: (clipId) => drafts.get(clipId),
    setDraft(clipId, captions) {
      if (drafts.get(clipId) === captions) return;
      if (captions === undefined) drafts.delete(clipId);
      else drafts.set(clipId, captions);
      listeners.forEach((l) => l());
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
