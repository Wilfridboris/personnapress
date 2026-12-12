"use client";

import { useId, useState } from "react";
import { Check, RotateCcw, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { groupClipsForReview, type Clip } from "@/lib/clipping/clipsApi";
import { formatClipTime } from "@/lib/clipping/playback";
import { clipDisplayStatus, statusLabel } from "@/lib/status";

interface ClipReviewListProps {
  clips: Clip[];
  selectedId: string | null;
  onSelect: (clip: Clip) => void;
  onAccept: (clip: Clip) => void;
  onDiscard: (clip: Clip) => void;
  onRestore: (clip: Clip) => void;
  /** Clip ids with a status change in flight (their actions wait). */
  busyIds?: ReadonlySet<string>;
}

/** Shown next to a clip action while another change to the same clip is saving. */
export const CLIP_BUSY_REASON = "Wait for this clip to save.";

/** Length shown for a clip: the effective length when pause cleanup is on. */
export function clipLength(clip: Clip): number {
  return clip.pause_threshold !== null ? clip.effective_duration_seconds : clip.duration_seconds;
}

/**
 * Clips of a recording for review (Stories 31.5, 34-42), grouped: Kept at the
 * top, then To review, then Discarded, each with a heading and a count. Within
 * a group the review order holds (best score first, manual clips last).
 * Selecting a clip loads it in the player; Keep, Discard and Restore act on
 * one clip.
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
  const baseId = useId();
  const groups = groupClipsForReview(clips);

  return (
    <ul className="space-y-5" aria-label="Clips">
      {groups.map((group) => {
        const key = group.status === "other" ? "other" : clipDisplayStatus(group.status).key;
        const label = statusLabel("clip", key) || "Other clips";
        const headingId = `${baseId}-${group.status}`;
        const count = group.clips.length;
        return (
          <li key={group.status} data-group={key}>
            <h4 id={headingId} className="text-sm font-semibold text-ink">
              <span className="sr-only">{`${label}, ${count} ${count === 1 ? "clip" : "clips"}`}</span>
              <span aria-hidden="true" className="flex items-baseline gap-2">
                {label}
                <span className="font-mono text-xs font-normal text-graphite tabular-nums">{count}</span>
              </span>
            </h4>
            <ul className="mt-2 space-y-3" aria-labelledby={headingId}>
              {group.clips.map((clip) => (
                <ClipRow
                  key={clip.id}
                  clip={clip}
                  selected={clip.id === selectedId}
                  busy={busyIds?.has(clip.id) ?? false}
                  onSelect={onSelect}
                  onAccept={onAccept}
                  onDiscard={onDiscard}
                  onRestore={onRestore}
                />
              ))}
            </ul>
          </li>
        );
      })}
    </ul>
  );
}

interface ClipRowProps {
  clip: Clip;
  selected: boolean;
  busy: boolean;
  onSelect: (clip: Clip) => void;
  onAccept: (clip: Clip) => void;
  onDiscard: (clip: Clip) => void;
  onRestore: (clip: Clip) => void;
}

function ClipRow({ clip, selected, busy, onSelect, onAccept, onDiscard, onRestore }: ClipRowProps) {
  const discarded = clip.status === "discarded";
  // The action pressed last shows the wait; the other one rests (focus stays on the pressed one).
  const [pressed, setPressed] = useState<"keep" | "discard" | null>(null);
  const waiting = (action: "keep" | "discard") => busy && pressed === action;
  /** The resting button while another action on this clip runs says why it waits. */
  const restReason = (action: "keep" | "discard") => (busy && !waiting(action) ? CLIP_BUSY_REASON : undefined);
  return (
    <li
      data-clip-id={clip.id}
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
        <span className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-xs text-graphite tabular-nums">
          <StatusBadge domain="clip" status={clipDisplayStatus(clip.status).key} />
          <span>{formatClipTime(clipLength(clip))}</span>
          <span>{clip.score !== null ? `Score ${clip.score}` : "Made by you"}</span>
          {clip.export_stale && <span>Edited since export</span>}
        </span>
        {clip.reason && <span className="mt-2 block text-sm text-graphite text-pretty break-words">{clip.reason}</span>}
      </button>
      <div className="mt-3 flex flex-wrap gap-2">
        {discarded ? (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            iconStart={RotateCcw}
            loading={busy}
            onClick={() => onRestore(clip)}
            aria-label={`Restore ${clip.title}`}
          >
            Restore
          </Button>
        ) : (
          <>
            {clip.status !== "accepted" && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                iconStart={Check}
                loading={waiting("keep")}
                disabledReason={restReason("keep")}
                onClick={() => {
                  setPressed("keep");
                  onAccept(clip);
                }}
                aria-label={`Keep ${clip.title}`}
              >
                Keep
              </Button>
            )}
            <Button
              type="button"
              variant="quiet"
              size="sm"
              iconStart={X}
              loading={waiting("discard")}
              disabledReason={restReason("discard")}
              onClick={() => {
                setPressed("discard");
                onDiscard(clip);
              }}
              aria-label={`Discard ${clip.title}`}
            >
              Discard
            </Button>
          </>
        )}
      </div>
    </li>
  );
}
