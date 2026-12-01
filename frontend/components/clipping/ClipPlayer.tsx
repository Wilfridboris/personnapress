"use client";

import { useEffect, useId, useImperativeHandle, useMemo, useRef, useState, type KeyboardEvent, type ReactNode, type Ref } from "react";
import { Pause, Play, RotateCcw } from "lucide-react";
import type { Clip } from "@/lib/clipping/clipsApi";
import { timelineForClip } from "@/lib/clipping/clipTimeline";
import { clipToSourceTime, type ClipTimeline } from "@/lib/clipping/timeline";
import { clipStartSource, displayClipTime, formatClipTime, planPlayback } from "@/lib/clipping/playback";

/** What an overlay (31.7 crop frame, 31.8 caption preview) is drawn from. */
export interface ClipPlayerOverlayContext {
  clip: Clip;
  timeline: ClipTimeline;
  /** Playhead in source seconds. */
  sourceTime: number;
  /** Playhead in clip seconds (after pause cuts). */
  clipTime: number;
  /** Intrinsic video size, 0 until metadata loads. */
  videoWidth: number;
  videoHeight: number;
  playing: boolean;
}

/** Imperative control for slots (31.8 selecting a caption cue seeks the player). */
export interface ClipPlayerHandle {
  /** Move the playhead to a clip time (after pause cuts), clamped to the clip. */
  seekClip(clipTime: number): void;
}

interface ClipPlayerProps {
  /** Imperative handle (React 19 ref prop). */
  ref?: Ref<ClipPlayerHandle>;
  /** The local recording selected in this session. Never uploaded. */
  file: File;
  clip: Clip;
  /** Called with the source playhead (once per frame while playing, and after seeks). */
  onSourceTime?: (sourceTime: number) => void;
  /** Drawn over the video frame, in a layer the size of the video box. */
  overlay?: (ctx: ClipPlayerOverlayContext) => ReactNode;
  createObjectURL?: (file: Blob) => string;
  revokeObjectURL?: (url: string) => void;
}

const SEEK_STEP = 1;
const LARGE_SEEK_STEP = 5;
const CANNOT_PLAY =
  "This browser cannot play this file's format in the preview. The clip list and the transcript still work.";

/**
 * Plays one clip's exact range from the local file (Story 31.5). With pause
 * cleanup on, it jumps over the removed pauses through the shared timeline
 * (`planPlayback`, CA-3) and shows clip time, not source time. No autoplay.
 */
export function ClipPlayer({
  ref,
  file,
  clip,
  onSourceTime,
  overlay,
  createObjectURL = (f) => URL.createObjectURL(f),
  revokeObjectURL = (u) => URL.revokeObjectURL(u),
}: ClipPlayerProps) {
  const labelId = useId();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [sourceTime, setSourceTime] = useState(() => clip.start_seconds);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [failed, setFailed] = useState(false);
  const createRef = useRef(createObjectURL);
  const revokeRef = useRef(revokeObjectURL);
  const onTimeRef = useRef(onSourceTime);
  useEffect(() => {
    onTimeRef.current = onSourceTime;
  });

  // Keyed on the values that shape the timeline, so a saved title or status
  // (a new clip object with the same range) does not rewind the preview.
  const timelineKey = JSON.stringify([clip.id, clip.start_seconds, clip.end_seconds, clip.keep_segments]);
  const timeline = useMemo<ClipTimeline | null>(() => {
    try {
      const [, start_seconds, end_seconds, keep_segments] = JSON.parse(timelineKey) as [
        string,
        number,
        number,
        Clip["keep_segments"],
      ];
      return timelineForClip({ start_seconds, end_seconds, keep_segments });
    } catch {
      return null;
    }
  }, [timelineKey]);
  const timelineRef = useRef(timeline);
  useEffect(() => {
    timelineRef.current = timeline;
  }, [timeline]);

  // One object URL per file; revoked when the file changes or the player unmounts.
  useEffect(() => {
    const created = createRef.current(file);
    const revoke = revokeRef.current;
    setUrl(created);
    setFailed(false);
    return () => revoke(created);
  }, [file]);

  // A different clip (or a new saved range) starts paused at its first kept frame.
  const [seenTimeline, setSeenTimeline] = useState(timeline);
  if (seenTimeline !== timeline) {
    setSeenTimeline(timeline);
    if (timeline) setSourceTime(clipStartSource(timeline));
  }
  useEffect(() => {
    const video = videoRef.current;
    if (!timeline) return;
    const start = clipStartSource(timeline);
    if (video) {
      if (!video.paused) video.pause();
      video.currentTime = start;
    }
    onTimeRef.current?.(start);
  }, [timeline]);

  /** Read the playhead; while playing, skip removed gaps and stop at the clip end. */
  function tick() {
    const video = videoRef.current;
    const tl = timelineRef.current;
    if (!video || !tl) return;
    let t = video.currentTime;
    if (!video.paused) {
      const plan = planPlayback(tl, t);
      if (plan.action === "seek") {
        video.currentTime = plan.to;
        t = plan.to;
      } else if (plan.action === "stop") {
        video.pause();
        video.currentTime = plan.at;
        t = plan.at;
      }
    }
    setSourceTime(t);
    onTimeRef.current?.(t);
  }
  const tickRef = useRef(tick);
  useEffect(() => {
    tickRef.current = tick;
  });

  // Per-frame polling while playing: `timeupdate` alone is too coarse (about 4 per second) for cuts.
  useEffect(() => {
    if (!playing || typeof requestAnimationFrame !== "function") return;
    let frame = 0;
    const loop = () => {
      tickRef.current();
      frame = requestAnimationFrame(loop);
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [playing]);

  function seekSource(t: number) {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = t;
    setSourceTime(t);
    onTimeRef.current?.(t);
  }

  function seekClip(clipTime: number) {
    if (!timeline) return;
    const c = Math.min(Math.max(0, clipTime), timeline.duration);
    const t = clipToSourceTime(timeline, c);
    if (t !== null) seekSource(t);
  }

  // A stable handle (the workspace keeps it in state): it calls the latest seekClip through a ref.
  const seekRef = useRef(seekClip);
  useEffect(() => {
    seekRef.current = seekClip;
  });
  useImperativeHandle(ref, () => ({ seekClip: (t: number) => seekRef.current(t) }), []);

  function togglePlay() {
    const video = videoRef.current;
    if (!video || !timeline || failed) return;
    if (!video.paused) {
      video.pause();
      return;
    }
    // From the end (or outside the clip), play from the start again.
    const start = clipStartSource(timeline);
    if (planPlayback(timeline, video.currentTime).action === "stop" || video.currentTime < start) {
      seekSource(start);
    }
    const result = video.play();
    if (result && typeof result.catch === "function") result.catch(() => setPlaying(false));
  }

  function restart() {
    if (timeline) seekSource(clipStartSource(timeline));
  }

  const clipTime = timeline ? displayClipTime(timeline, sourceTime) : 0;
  const duration = timeline?.duration ?? 0;

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement;
    const onButton = target.tagName === "BUTTON";
    const onSlider = target instanceof HTMLInputElement && target.type === "range";
    // Typing in a field (for example inside an overlay) keeps its own keys.
    const typing = target.isContentEditable || (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) && !onSlider);
    if (typing) return;
    if (event.key === " " && !onButton) {
      event.preventDefault();
      togglePlay();
    } else if ((event.key === "ArrowLeft" || event.key === "ArrowRight") && !onSlider) {
      event.preventDefault();
      const step = event.shiftKey ? LARGE_SEEK_STEP : SEEK_STEP;
      seekClip(clipTime + (event.key === "ArrowLeft" ? -step : step));
    }
  }

  if (!timeline) {
    return <p className="text-sm text-ink">This clip has no playable range.</p>;
  }

  return (
    <div
      role="group"
      aria-labelledby={labelId}
      tabIndex={0}
      onKeyDown={onKeyDown}
      className="focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
    >
      <span id={labelId} className="sr-only">
        Clip preview. Space plays or pauses, arrow keys move one second, with Shift five seconds.
      </span>
      {failed ? (
        <p role="alert" className="border-[1.5px] border-ink bg-paper p-4 text-sm text-ink text-pretty">
          {CANNOT_PLAY}
        </p>
      ) : (
        <div className="relative aspect-video w-full overflow-hidden border-[1.5px] border-ink bg-ink">
          <video
            ref={videoRef}
            src={url ?? undefined}
            preload="metadata"
            playsInline
            tabIndex={-1}
            aria-hidden="true"
            className="absolute inset-0 size-full object-contain"
            onLoadedMetadata={(e) => {
              const v = e.currentTarget;
              setSize({ w: v.videoWidth, h: v.videoHeight });
              v.currentTime = clipStartSource(timeline);
            }}
            onPlay={() => setPlaying(true)}
            onPause={() => {
              setPlaying(false);
              tickRef.current();
            }}
            onTimeUpdate={() => tickRef.current()}
            onSeeked={() => tickRef.current()}
            onError={(e) => {
              const code = e.currentTarget.error?.code;
              // 3 MEDIA_ERR_DECODE, 4 MEDIA_ERR_SRC_NOT_SUPPORTED: the element cannot play this codec.
              if (code === 3 || code === 4) {
                setFailed(true);
                setPlaying(false);
              }
            }}
          />
          {overlay && (
            <div className="absolute inset-0" data-slot="player-overlay">
              {overlay({
                clip,
                timeline,
                sourceTime,
                clipTime,
                videoWidth: size.w,
                videoHeight: size.h,
                playing,
              })}
            </div>
          )}
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={togglePlay}
          disabled={failed}
          aria-label={playing ? "Pause" : "Play"}
          className="inline-flex size-11 items-center justify-center border-[1.5px] border-ink bg-ink text-paper transition-colors hover:bg-paper hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50"
        >
          {playing ? <Pause className="size-4" aria-hidden="true" /> : <Play className="size-4" aria-hidden="true" />}
        </button>
        <button
          type="button"
          onClick={restart}
          disabled={failed}
          aria-label="Restart the clip"
          className="inline-flex size-11 items-center justify-center border-[1.5px] border-ink bg-paper text-ink transition-colors hover:bg-ink hover:text-paper focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50"
        >
          <RotateCcw className="size-4" aria-hidden="true" />
        </button>
        <input
          type="range"
          min={0}
          max={duration}
          step={0.1}
          value={Math.min(clipTime, duration)}
          disabled={failed}
          onChange={(e) => seekClip(Number(e.target.value))}
          aria-label="Clip position"
          aria-valuetext={`${formatClipTime(clipTime)} of ${formatClipTime(duration)}`}
          className="h-11 min-w-0 flex-1 cursor-pointer accent-ink"
        />
        <span className="font-mono text-sm text-ink tabular-nums" aria-hidden="true">
          {formatClipTime(clipTime)} / {formatClipTime(duration)}
        </span>
      </div>
    </div>
  );
}
