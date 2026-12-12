"use client";

import { useEffect, useId, useRef, useState } from "react";
import { AudioLines } from "lucide-react";
import { APIError } from "@/lib/api";
import {
  pauseCleanupApi,
  PAUSE_THRESHOLD_DEFAULT,
  PAUSE_THRESHOLD_MAX,
  PAUSE_THRESHOLD_MIN,
  PAUSE_THRESHOLD_STEP,
  type Clip,
  type PauseCleanupApi,
} from "@/lib/clipping/clipsApi";

interface PauseCleanupControlProps {
  clientId: string;
  recordingId: string;
  clip: Clip;
  api?: PauseCleanupApi;
  /** Called with the updated clip after each saved change (31.5 rebuilds its timeline). */
  onChange?: (clip: Clip) => void;
  /** Wait after the last threshold step before saving, in milliseconds. */
  debounceMs?: number;
}

const SAVE_ERROR = "Pause cleanup could not be saved. Check your connection and try again.";

/** "8.4 s" or "1 min 12.5 s": short, plain durations for the status line. */
export function formatSeconds(seconds: number): string {
  const tenths = Math.round(Math.max(0, seconds) * 10);
  const minutes = Math.floor(tenths / 600);
  const rest = (tenths - minutes * 600) / 10;
  return minutes > 0 ? `${minutes} min ${rest.toFixed(1)} s` : `${rest.toFixed(1)} s`;
}

/** The bounded status line for a saved clip. */
export function pauseCleanupLine(clip: Clip): string {
  const length = `Clip length ${formatSeconds(clip.effective_duration_seconds)}.`;
  if (clip.pause_threshold === null) return `Pause cleanup is off. ${length}`;
  if (clip.removed_seconds <= 0) {
    return `No pauses longer than ${formatSeconds(clip.pause_threshold)} in this clip. ${length}`;
  }
  return `Removed ${formatSeconds(clip.removed_seconds)} of pauses. ${length}`;
}

function clampThreshold(value: number): number {
  const stepped = Math.round(value / PAUSE_THRESHOLD_STEP) * PAUSE_THRESHOLD_STEP;
  return Number(Math.min(PAUSE_THRESHOLD_MAX, Math.max(PAUSE_THRESHOLD_MIN, stepped)).toFixed(1));
}

/**
 * Pause cleanup for one clip (Story 31.6), placed by the clip review (31.5).
 * A labelled switch turns it on or off; the pause length is a keyboard
 * operable slider saved shortly after the last step. The server computes the
 * cuts; the status line reports the time removed and the clip length.
 */
export function PauseCleanupControl({
  clientId,
  recordingId,
  clip,
  api = pauseCleanupApi,
  onChange,
  debounceMs = 500,
}: PauseCleanupControlProps) {
  const headingId = useId();
  const sliderId = useId();
  const hintId = useId();
  const [saved, setSaved] = useState<Clip>(clip);
  const [enabled, setEnabled] = useState(clip.pause_threshold !== null);
  const [threshold, setThreshold] = useState(clip.pause_threshold ?? PAUSE_THRESHOLD_DEFAULT);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [source, setSource] = useState(clip);
  const requestRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onChangeRef = useRef(onChange);
  /** The last clip the server confirmed; a failed save falls back to it. */
  const savedRef = useRef<Clip>(clip);
  const chainRef = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  const [resets, setResets] = useState(0);

  // A different clip, or a copy changed elsewhere (a 31.5 trim recomputes the
  // cuts), resets the control. The parent echoing our own saved clip does not.
  const isEcho = clip.id === saved.id && clip.updated_at === saved.updated_at;
  if (clip !== source && (clip.id !== source.id || clip.updated_at !== source.updated_at)) {
    setSource(clip);
    if (!isEcho) {
      setSaved(clip);
      setEnabled(clip.pause_threshold !== null);
      setThreshold(clip.pause_threshold ?? PAUSE_THRESHOLD_DEFAULT);
      setError(null);
      setSaving(false);
      setResets((n) => n + 1);
    }
  }

  useEffect(() => {
    savedRef.current = saved;
  }, [saved]);

  useEffect(() => {
    // After an outside reset: drop a pending save and ignore answers to older requests.
    if (resets === 0) return;
    requestRef.current += 1;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
  }, [resets]);

  useEffect(
    () => () => {
      requestRef.current += 1; // answers after unmount are ignored
      if (timerRef.current) clearTimeout(timerRef.current);
    },
    [],
  );

  /**
   * Saves run one at a time, in order, so the server never applies an older
   * change after a newer one; a save superseded while it waits is skipped.
   */
  function save(nextEnabled: boolean, nextThreshold: number) {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    const request = ++requestRef.current;
    setSaving(true);
    setError(null);
    chainRef.current = chainRef.current.then(() => run(request, nextEnabled, nextThreshold));
  }

  async function run(request: number, nextEnabled: boolean, nextThreshold: number) {
    if (request !== requestRef.current) return;
    try {
      const next = nextEnabled
        ? await api.enablePauseCleanup(clientId, recordingId, clip.id, nextThreshold)
        : await api.disablePauseCleanup(clientId, recordingId, clip.id);
      if (request !== requestRef.current) return;
      savedRef.current = next;
      setSaved(next);
      setEnabled(next.pause_threshold !== null);
      setThreshold(next.pause_threshold ?? nextThreshold);
      onChangeRef.current?.(next);
    } catch (err) {
      if (request !== requestRef.current) return;
      // Server refusals (too short, no words) carry a plain message.
      setError(err instanceof APIError && err.message ? err.message : SAVE_ERROR);
      const last = savedRef.current;
      setEnabled(last.pause_threshold !== null);
      setThreshold(last.pause_threshold ?? nextThreshold);
    } finally {
      if (request === requestRef.current) setSaving(false);
    }
  }

  function toggle() {
    if (saving) return; // one switch change at a time; the status line says it is saving
    const next = !enabled;
    setEnabled(next);
    save(next, threshold);
  }

  function changeThreshold(raw: number) {
    if (!Number.isFinite(raw)) return;
    const value = clampThreshold(raw);
    setThreshold(value);
    if (!enabled) return; // chosen now, used when cleanup is turned on
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => save(true, value), debounceMs);
  }

  const line = saving ? "Saving pause cleanup." : pauseCleanupLine(saved);

  return (
    <section
      aria-labelledby={headingId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
    >
      <div className="flex items-start gap-4">
        <AudioLines className="mt-0.5 size-6 shrink-0 text-ink" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h3 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
            Pause cleanup
          </h3>

          <div className="mt-4 flex min-h-11 items-center justify-between gap-4">
            <span id={`${headingId}-switch`} className="text-sm font-medium text-ink">
              Remove pauses
            </span>
            <button
              type="button"
              role="switch"
              aria-checked={enabled}
              aria-disabled={saving || undefined}
              aria-describedby={saving ? `${headingId}-wait` : undefined}
              aria-labelledby={`${headingId}-switch`}
              onClick={toggle}
              className="inline-flex min-h-11 min-w-16 items-center border-[1.5px] border-ink bg-paper p-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 aria-checked:bg-ink aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
            >
              <span
                aria-hidden="true"
                className={`block size-7 border-[1.5px] border-ink motion-safe:transition-transform motion-safe:duration-200 ${
                  enabled ? "translate-x-6 bg-paper" : "translate-x-0 bg-ink"
                }`}
              />
            </button>
          </div>

          {saving && (
            <p id={`${headingId}-wait`} className="text-xs text-graphite">
              Wait for pause cleanup to save.
            </p>
          )}

          <div className="mt-4">
            <div className="flex items-baseline justify-between gap-4">
              <label htmlFor={sliderId} className="text-sm font-medium text-ink">
                Remove pauses longer than
              </label>
              {/* The slider announces its value itself (aria-valuetext). */}
              <span aria-hidden="true" className="font-mono text-sm text-ink">
                {threshold.toFixed(1)} s
              </span>
            </div>
            <input
              id={sliderId}
              type="range"
              min={PAUSE_THRESHOLD_MIN}
              max={PAUSE_THRESHOLD_MAX}
              step={PAUSE_THRESHOLD_STEP}
              value={threshold}
              aria-describedby={hintId}
              aria-valuetext={`${threshold.toFixed(1)} seconds`}
              onChange={(e) => changeThreshold(Number(e.currentTarget.value))}
              className="mt-2 h-11 w-full cursor-pointer accent-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 "
            />
            <p id={hintId} className="text-sm text-pretty text-graphite">
              A short pause is kept before and after every word, so speech is not clipped.
            </p>
          </div>

          <p
            role="status"
            aria-live="polite"
            className="mt-4 max-w-full font-mono text-sm break-words text-graphite"
          >
            {line}
          </p>

          {error && (
            <p role="alert" className="mt-3 text-sm text-pretty text-ink">
              {error}
            </p>
          )}
        </div>
      </div>
    </section>
  );
}
