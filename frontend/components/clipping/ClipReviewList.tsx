"use client";

import { Check, RotateCcw, X } from "lucide-react";
import type { Clip } from "@/lib/clipping/clipsApi";
import { formatClipTime } from "@/lib/clipping/playback";

interface ClipReviewListProps {
  clips: Clip[];
  selectedId: string | null;
  onSelect: (clip: Clip) => void;
  onAccept: (clip: Clip) => void;
  onDiscard: (clip: Clip) => void;
  onRestore: (clip: Clip) => void;
  /** Clip ids with a status change in flight (their actions are disabled). */
  busyIds?: ReadonlySet<string>;
}

const STATUS_LABEL: Record<Clip["status"], string> = {
  suggested: "To review",
  accepted: "Accepted",
  discarded: "Discarded",
};

const ACTION =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink px-3 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";

/** Length shown for a clip: the effective length when pause cleanup is on. */
export function clipLength(clip: Clip): number {
  return clip.pause_threshold !== null ? clip.effective_duration_seconds : clip.duration_seconds;
}

/**
 * Clips of a recording for review (Story 31.5), in the order given (the
 * workspace sorts best score first, manual clips last). Selecting a clip
 * loads it in the player; accept, discard and restore act on one clip.
 */
export function ClipReviewList({
  clips,
  selectedId,
  onSelect,
  onAccept,
  onDiscard,
  onRestore,
  busyIds,
}: ClipReviewListProps) {
  return (
    <ul className="space-y-3" aria-label="Clips">
      {clips.map((clip) => {
        const selected = clip.id === selectedId;
        const busy = busyIds?.has(clip.id) ?? false;
        const discarded = clip.status === "discarded";
        return (
          <li
            key={clip.id}
            className={
              "border-[1.5px] border-ink p-4 " +
              (selected ? "bg-paper shadow-[4px_4px_0px_#111111]" : "bg-white") +
              (discarded ? " text-graphite" : " text-ink")
            }
          >
            <button
              type="button"
              onClick={() => onSelect(clip)}
              aria-pressed={selected}
              className="block min-h-11 w-full min-w-0 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
            >
              <span className="block font-semibold text-pretty break-words">{clip.title}</span>
              {clip.hook && <span className="mt-1 block text-sm text-pretty break-words">{clip.hook}</span>}
              <span className="mt-2 flex flex-wrap gap-x-3 gap-y-1 font-mono text-xs text-graphite tabular-nums">
                <span>{formatClipTime(clipLength(clip))}</span>
                <span>{clip.score !== null ? `Score ${clip.score}` : "Made by you"}</span>
                <span>{STATUS_LABEL[clip.status]}</span>
                {clip.export_stale && <span>Edited since export</span>}
              </span>
              {clip.reason && <span className="mt-2 block text-sm text-graphite text-pretty break-words">{clip.reason}</span>}
            </button>
            <div className="mt-3 flex flex-wrap gap-2">
              {discarded ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onRestore(clip)}
                  aria-label={`Restore ${clip.title}`}
                  className={ACTION + " bg-paper text-ink hover:bg-ink hover:text-paper"}
                >
                  <RotateCcw className="size-4" aria-hidden="true" />
                  Restore
                </button>
              ) : (
                <>
                  {clip.status !== "accepted" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onAccept(clip)}
                      aria-label={`Accept ${clip.title}`}
                      className={ACTION + " bg-ink text-paper hover:bg-paper hover:text-ink"}
                    >
                      <Check className="size-4" aria-hidden="true" />
                      Accept
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onDiscard(clip)}
                    aria-label={`Discard ${clip.title}`}
                    className={ACTION + " bg-paper text-ink hover:bg-ink hover:text-paper"}
                  >
                    <X className="size-4" aria-hidden="true" />
                    Discard
                  </button>
                </>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
