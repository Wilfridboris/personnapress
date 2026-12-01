/**
 * Shared state between the reframe settings and the crop overlay (Story 31.7).
 *
 * The player re-renders its overlay slot on every animation frame; the crop
 * frame must not. A `TimeBridge` publishes the playhead and video size here,
 * and the overlay moves its frame by setting a style in a listener (no React
 * render per frame). The live manual position (while dragging or sliding,
 * before the save lands) is also kept here, keyed by clip.
 */

export interface PlayerSnapshot {
  sourceTime: number;
  videoWidth: number;
  videoHeight: number;
}

export interface ReframeStore {
  getPlayer(): PlayerSnapshot;
  setPlayer(next: PlayerSnapshot): void;
  subscribePlayer(listener: () => void): () => void;
  /** Live manual centre for a clip, or undefined when none is pending. */
  getDraft(clipId: string): number | undefined;
  setDraft(clipId: string, x: number | undefined): void;
  subscribeDraft(listener: () => void): () => void;
  /** The overlay finished a drag: the settings panel saves this manual position. */
  commit(clipId: string, x: number): void;
  onCommit(listener: (clipId: string, x: number) => void): () => void;
}

export function createReframeStore(): ReframeStore {
  let player: PlayerSnapshot = { sourceTime: 0, videoWidth: 0, videoHeight: 0 };
  const drafts = new Map<string, number>();
  const playerListeners = new Set<() => void>();
  const draftListeners = new Set<() => void>();
  const commitListeners = new Set<(clipId: string, x: number) => void>();
  return {
    getPlayer: () => player,
    setPlayer(next) {
      if (
        next.sourceTime === player.sourceTime &&
        next.videoWidth === player.videoWidth &&
        next.videoHeight === player.videoHeight
      ) {
        return;
      }
      player = next;
      playerListeners.forEach((l) => l());
    },
    subscribePlayer(listener) {
      playerListeners.add(listener);
      return () => playerListeners.delete(listener);
    },
    getDraft: (clipId) => drafts.get(clipId),
    setDraft(clipId, x) {
      if (drafts.get(clipId) === x) return;
      if (x === undefined) drafts.delete(clipId);
      else drafts.set(clipId, x);
      draftListeners.forEach((l) => l());
    },
    subscribeDraft(listener) {
      draftListeners.add(listener);
      return () => draftListeners.delete(listener);
    },
    commit(clipId, x) {
      // Nobody to save it: drop the draft rather than show an unsaved position.
      if (commitListeners.size === 0) {
        drafts.delete(clipId);
        draftListeners.forEach((l) => l());
      }
      commitListeners.forEach((l) => l(clipId, x));
    },
    onCommit(listener) {
      commitListeners.add(listener);
      return () => commitListeners.delete(listener);
    },
  };
}
