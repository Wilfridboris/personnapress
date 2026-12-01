"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Save, Undo2 } from "lucide-react";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";
import {
  LARGE_WORD_STEP,
  nearestBoundary,
  problemMessage,
  spanProblem,
  spanRange,
  stepSpan,
  wordSpanForRange,
  type WordSpan,
} from "@/lib/clipping/clipRange";
import { formatClipTime } from "@/lib/clipping/playback";
import type { TranscriptWord } from "@/lib/clipping/transcriptionApi";

interface ClipTrimControlProps {
  clip: Clip;
  /** Loaded transcript words, in order. */
  words: readonly TranscriptWord[];
  /** Saves a new source range; resolves with the server's snapped clip. */
  onSave: (startSeconds: number, endSeconds: number) => Promise<Clip>;
  disabled?: boolean;
}

/** Seconds of transcript shown around the saved range. */
const CONTEXT_SECONDS = 15;
const PREVIEW_WORDS = 6;
const SAVE_ERROR = "The new range could not be saved. Check your connection and try again.";

function formatSource(seconds: number): string {
  return formatClipTime(seconds);
}

function previewText(words: readonly TranscriptWord[], from: number, to: number): string {
  return words
    .slice(from, to + 1)
    .map((w) => w.text)
    .join(" ");
}

/**
 * Two-handle trim over a zoomed window of the transcript timeline (Story 31.5).
 * Handles snap to word boundaries as they move (start to word starts, end to
 * word ends), by pointer or keyboard (arrows one word, Shift or Page keys five
 * words, Home and End to the window edge). Save sends the range; the server
 * snaps again and its answer is shown.
 */
export function ClipTrimControl({ clip, words, onSave, disabled = false }: ClipTrimControlProps) {
  const headingId = useId();
  const statusId = useId();
  const trackRef = useRef<HTMLDivElement>(null);
  const savedSpan = wordSpanForRange(words, clip.start_seconds, clip.end_seconds);
  const [span, setSpan] = useState<WordSpan | null>(savedSpan);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const dragRef = useRef<"start" | "end" | null>(null);
  const clipIdRef = useRef(clip.id);
  useEffect(() => {
    clipIdRef.current = clip.id;
  }, [clip.id]);
  // A new clip, a newly saved range or newly loaded words reset the handles to the saved range.
  const rangeKey = `${clip.id}:${clip.start_seconds}:${clip.end_seconds}:${words.length}`;
  const [seenKey, setSeenKey] = useState(rangeKey);
  const [seenClipId, setSeenClipId] = useState(clip.id);
  if (seenKey !== rangeKey) {
    setSeenKey(rangeKey);
    setSpan(savedSpan);
    if (seenClipId !== clip.id) {
      setSeenClipId(clip.id);
      setMessage(null);
      setError(null);
    }
  }

  if (words.length === 0) {
    return <p className="text-sm text-graphite">Trim needs the transcript words, which are not loaded.</p>;
  }
  if (!savedSpan || !span) {
    return <p className="text-sm text-graphite">This clip&apos;s range has no transcript words, so it cannot be trimmed here.</p>;
  }

  const range = spanRange(words, span);
  const saved = spanRange(words, savedSpan);
  // The window is the saved range plus context; it only grows to include a handle moved
  // past it by keyboard, never by its own padding, so a drag never rescales the track under the pointer.
  const windowStart = Math.max(words[0].start, Math.min(saved.start - CONTEXT_SECONDS, range.start));
  const windowEnd = Math.min(words[words.length - 1].end, Math.max(saved.end + CONTEXT_SECONDS, range.end));
  const windowLength = Math.max(0.001, windowEnd - windowStart);
  const percent = (t: number) => ((t - windowStart) / windowLength) * 100;
  const changed = span.first !== savedSpan.first || span.last !== savedSpan.last;
  const problem = spanProblem(words, span);

  function update(next: WordSpan) {
    setSpan(next);
    setMessage(null);
    setError(null);
  }

  function onHandleKey(handle: "start" | "end", event: KeyboardEvent<HTMLDivElement>) {
    if (disabled || saving || !span) return;
    const big = event.shiftKey || event.key === "PageUp" || event.key === "PageDown";
    let delta = 0;
    if (event.key === "ArrowLeft" || event.key === "ArrowDown" || event.key === "PageDown") delta = -1;
    else if (event.key === "ArrowRight" || event.key === "ArrowUp" || event.key === "PageUp") delta = 1;
    else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      const edge = event.key === "Home" ? windowStart : windowEnd;
      const k = nearestBoundary(words, edge, handle);
      update(handle === "start" ? { ...span, first: Math.min(k, span.last) } : { ...span, last: Math.max(k, span.first) });
      return;
    } else return;
    event.preventDefault();
    update(stepSpan(span, handle, delta * (big ? LARGE_WORD_STEP : 1), words.length));
  }

  function timeAt(clientX: number): number | null {
    const rect = trackRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return null;
    const fraction = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    return windowStart + fraction * windowLength;
  }

  function onPointerDown(handle: "start" | "end", event: PointerEvent<HTMLDivElement>) {
    if (disabled || saving) return;
    dragRef.current = handle;
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const handle = dragRef.current;
    if (!handle || !span) return;
    const t = timeAt(event.clientX);
    if (t === null) return;
    const k = nearestBoundary(words, t, handle);
    const next = handle === "start" ? { ...span, first: Math.min(k, span.last) } : { ...span, last: Math.max(k, span.first) };
    if (next.first !== span.first || next.last !== span.last) update(next);
  }

  function onPointerUp(event: PointerEvent<HTMLDivElement>) {
    dragRef.current = null;
    event.currentTarget.releasePointerCapture?.(event.pointerId);
  }

  async function save() {
    if (!span || problem || !changed) return;
    const savingFor = clip.id;
    setSaving(true);
    setError(null);
    try {
      const result = await onSave(range.start, range.end);
      if (clipIdRef.current !== savingFor) return; // another clip is shown now
      const snapped = wordSpanForRange(words, result.start_seconds, result.end_seconds);
      if (snapped) setSpan(snapped);
      setMessage(`Saved: ${formatSource(result.start_seconds)} to ${formatSource(result.end_seconds)}.`);
    } catch (e) {
      if (clipIdRef.current === savingFor) setError(e instanceof APIError ? e.message : SAVE_ERROR);
    } finally {
      setSaving(false);
    }
  }

  function handle(kind: "start" | "end") {
    const position = kind === "start" ? span!.first : span!.last;
    const word = words[position];
    const t = kind === "start" ? word.start : word.end;
    const label = kind === "start" ? "Clip start" : "Clip end";
    return (
      <div
        role="slider"
        tabIndex={disabled ? -1 : 0}
        aria-label={label}
        aria-describedby={statusId}
        aria-disabled={disabled || saving}
        aria-valuemin={Math.round(windowStart * 10) / 10}
        aria-valuemax={Math.round(windowEnd * 10) / 10}
        aria-valuenow={Math.round(t * 10) / 10}
        aria-valuetext={`${label} ${formatSource(t)}, ${kind === "start" ? "first" : "last"} word ${word.text}`}
        onKeyDown={(e) => onHandleKey(kind, e)}
        onPointerDown={(e) => onPointerDown(kind, e)}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        data-handle={kind}
        style={{ left: `${percent(t)}%` }}
        className="absolute top-1/2 flex size-11 -translate-x-1/2 -translate-y-1/2 cursor-ew-resize touch-none items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink aria-disabled:cursor-not-allowed"
      >
        <span aria-hidden="true" className="h-9 w-2 border-[1.5px] border-ink bg-ink" />
      </div>
    );
  }

  const statusText =
    error ??
    message ??
    (problem
      ? problemMessage(problem)
      : `${formatSource(range.start)} to ${formatSource(range.end)}, ${(range.end - range.start).toFixed(1)} seconds${changed ? ", not saved" : ""}.`);

  return (
    <section aria-labelledby={headingId} className="border-[1.5px] border-ink bg-white p-4 sm:p-6">
      <h3 id={headingId} className="text-base font-semibold text-ink">
        Trim
      </h3>
      <div className="mt-4 flex justify-between font-mono text-xs text-graphite tabular-nums" aria-hidden="true">
        <span>{formatSource(windowStart)}</span>
        <span>{formatSource(windowEnd)}</span>
      </div>
      <div ref={trackRef} className="relative mt-1 h-12 border-[1.5px] border-ink bg-paper" data-testid="trim-track">
        <div
          aria-hidden="true"
          className="absolute inset-y-0 bg-ink/15"
          style={{ left: `${percent(range.start)}%`, width: `${percent(range.end) - percent(range.start)}%` }}
        />
        {handle("start")}
        {handle("end")}
      </div>
      <dl className="mt-4 grid gap-2 text-sm text-ink">
        <div>
          <dt className="inline font-medium">Starts with: </dt>
          <dd className="inline break-words">{previewText(words, span.first, Math.min(span.last, span.first + PREVIEW_WORDS - 1))}</dd>
        </div>
        <div>
          <dt className="inline font-medium">Ends with: </dt>
          <dd className="inline break-words">{previewText(words, Math.max(span.first, span.last - PREVIEW_WORDS + 1), span.last)}</dd>
        </div>
      </dl>
      <p id={statusId} role="status" aria-live="polite" className="mt-3 font-mono text-sm text-graphite text-pretty">
        {statusText}
      </p>
      <div className="mt-4 flex flex-wrap gap-3">
        <button
          type="button"
          onClick={() => void save()}
          disabled={disabled || saving || !changed || problem !== null}
          className="inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink bg-ink px-4 text-sm font-medium text-paper transition-colors hover:bg-paper hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50"
        >
          <Save className="size-4" aria-hidden="true" />
          {saving ? "Saving" : "Save range"}
        </button>
        <button
          type="button"
          onClick={() => update(savedSpan)}
          disabled={disabled || saving || !changed}
          className="inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink bg-paper px-4 text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-paper focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50"
        >
          <Undo2 className="size-4" aria-hidden="true" />
          Cancel
        </button>
      </div>
    </section>
  );
}
