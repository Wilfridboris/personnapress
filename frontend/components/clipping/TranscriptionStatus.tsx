"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { ArrowRight, FileText, RotateCcw } from "lucide-react";
import { APIError } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { limitRefusal, resetSentence, type LimitRefusal } from "@/lib/clipping/usageApi";
import {
  isTranscriptionRunning,
  transcriptionApi,
  transcriptionLine,
  type TranscriptionApi,
  type TranscriptionStatus as Status,
} from "@/lib/clipping/transcriptionApi";

interface TranscriptionStatusProps {
  clientId: string;
  recordingId: string;
  api?: TranscriptionApi;
  /** Poll interval while transcribing, in milliseconds. */
  pollMs?: number;
  /** Called once when the transcript becomes available. */
  onTranscribed?: (status: Status) => void;
  /** The start button's label (s41: "Transcribe and find clips"). */
  startLabel?: string;
  /** Called once a start (or retry) was accepted by the server. */
  onStart?: () => void;
  /** Called when a start is refused or fails, or the transcription itself fails (s41 clears its chain). */
  onFailure?: () => void;
}

const LOAD_ERROR = "The transcription status could not be loaded. Check your connection and try again.";

/**
 * Transcription status for one recording (Story 31.3), mounted by the Clips
 * area (Story 31.12). Starts or retries transcription, shows parts progress
 * in a bounded status line, and a plain reason when it stops.
 */
export function TranscriptionStatus({
  clientId,
  recordingId,
  api = transcriptionApi,
  pollMs = 3000,
  onTranscribed,
  startLabel = "Transcribe",
  onStart,
  onFailure,
}: TranscriptionStatusProps) {
  const headingId = useId();
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** Story 31.11: a plan-limit refusal keeps its reset date and upgrade link. */
  const [refusal, setRefusal] = useState<LimitRefusal | null>(null);
  const [starting, setStarting] = useState(false);
  const [checking, setChecking] = useState(false);
  /** Set before the start call so a second click never starts twice. */
  const startingRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lineRef = useRef<HTMLParagraphElement>(null);
  /** Bumped per recording and on unmount; a response from an older generation is ignored. */
  const genRef = useRef(0);
  const statusRef = useRef<Status | null>(null);
  const failuresRef = useRef(0);
  const notifiedRef = useRef<string | null>(null);
  const onTranscribedRef = useRef(onTranscribed);
  const onFailureRef = useRef(onFailure);
  /** The latest poll, so a scheduled tick can call it without a self-reference. */
  const pollRef = useRef<(gen: number, keepError?: boolean) => Promise<void>>(async () => {});

  useEffect(() => {
    onTranscribedRef.current = onTranscribed;
    onFailureRef.current = onFailure;
  }, [onTranscribed, onFailure]);

  const schedule = useCallback((gen: number, delay: number, run: (gen: number) => void) => {
    if (timerRef.current) clearTimeout(timerRef.current);
    const tick = () => {
      if (gen !== genRef.current) return;
      // Pause while the tab is hidden; check again a moment later.
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        timerRef.current = setTimeout(tick, delay);
        return;
      }
      run(gen);
    };
    timerRef.current = setTimeout(tick, delay);
  }, []);

  const apply = useCallback(
    (next: Status, keepError = false) => {
      statusRef.current = next;
      failuresRef.current = 0;
      setStatus(next);
      if (!keepError) {
        setError(null);
        setRefusal(null);
      }
      if (next.recording_status === "transcription_failed") onFailureRef.current?.();
      const key = `${clientId}/${recordingId}`;
      if (next.transcript_available && notifiedRef.current !== key) {
        notifiedRef.current = key;
        onTranscribedRef.current?.(next);
      }
    },
    [clientId, recordingId],
  );

  const poll = useCallback(
    async (gen: number, keepError = false) => {
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = null;
      setChecking(true);
      try {
        const next = await api.status(clientId, recordingId);
        if (gen !== genRef.current) return;
        apply(next, keepError);
        if (isTranscriptionRunning(next)) schedule(gen, pollMs, (g) => void pollRef.current(g));
      } catch {
        if (gen !== genRef.current) return;
        if (!keepError) {
          setError(LOAD_ERROR);
          setRefusal(null);
        }
        // Keep following a run through a network blip, backing off up to 30 seconds.
        if (isTranscriptionRunning(statusRef.current)) {
          failuresRef.current += 1;
          const delay = Math.min(30_000, pollMs * 2 ** failuresRef.current);
          schedule(gen, delay, (g) => void pollRef.current(g));
        }
      } finally {
        if (gen === genRef.current) setChecking(false);
      }
    },
    [api, apply, clientId, recordingId, pollMs, schedule],
  );

  useEffect(() => {
    pollRef.current = poll;
  }, [poll]);

  useEffect(() => {
    const gen = ++genRef.current;
    statusRef.current = null;
    failuresRef.current = 0;
    void poll(gen);
    return () => {
      genRef.current += 1;
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = null;
    };
  }, [poll]);

  async function start() {
    const gen = genRef.current;
    if (startingRef.current) return;
    startingRef.current = true;
    setStarting(true);
    try {
      const next = await api.start(clientId, recordingId);
      if (gen !== genRef.current) return;
      onStart?.();
      apply(next);
      lineRef.current?.focus(); // the button that had focus is gone
      if (isTranscriptionRunning(next)) schedule(gen, pollMs, (g) => void poll(g));
    } catch (err) {
      if (gen !== genRef.current) return;
      onFailureRef.current?.();
      // Server refusals carry a plain message; anything else (offline) gets ours.
      setRefusal(limitRefusal(err));
      setError(
        err instanceof APIError && err.message
          ? err.message
          : "Transcription could not start. Check your connection and try again.",
      );
      void poll(gen, true); // the state may have moved on; keep the reason on screen
    } finally {
      startingRef.current = false;
      if (gen === genRef.current) setStarting(false);
    }
  }

  const running = isTranscriptionRunning(status);
  const failed = status?.recording_status === "transcription_failed";
  const canStart = status?.recording_status === "audio_ready";
  const percent =
    running && status && status.parts_total > 0
      ? Math.round((status.parts_done / status.parts_total) * 100)
      : null;

  return (
    <section
      aria-labelledby={headingId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
    >
      <div className="flex items-start gap-4">
        <FileText className="mt-0.5 size-6 shrink-0 text-ink" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h3 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
            Transcription
          </h3>

          <p
            ref={lineRef}
            tabIndex={-1}
            role="status"
            aria-live="polite"
            className="mt-3 max-w-full truncate font-mono text-sm text-graphite focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
          >
            {error && !status ? "Status not available." : transcriptionLine(status)}
          </p>

          {percent !== null && (
            <div
              role="progressbar"
              aria-label="Transcription progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
              aria-valuetext={`${status?.parts_done ?? 0} of ${status?.parts_total ?? 0} parts done`}
              className="mt-2 h-2 w-full border-[1.5px] border-ink bg-paper"
            >
              <div
                className="h-full bg-ink motion-safe:transition-[width] motion-safe:duration-300"
                style={{ width: `${percent}%` }}
              />
            </div>
          )}

          {running && (
            <p className="mt-3 text-sm text-pretty text-graphite">
              You can leave this page. Transcription continues and finished parts are kept.
            </p>
          )}

          {failed && status?.failure_message && (
            <p role="alert" className="mt-3 text-sm text-pretty text-ink">
              {status.failure_message}
            </p>
          )}

          {error && (
            <p role="alert" className="mt-3 text-sm text-pretty text-ink">
              {error}
            </p>
          )}

          {error && refusal && (
            <div className="mt-3">
              {resetSentence(refusal, "Your allowance resets on") && (
                <p className="text-sm text-graphite">{resetSentence(refusal, "Your allowance resets on")}</p>
              )}
              {refusal.upgradeHref && (
                <Button href={refusal.upgradeHref} variant="secondary" iconEnd={ArrowRight} className="mt-3">
                  See plans
                </Button>
              )}
            </div>
          )}

          {(canStart || failed || error) && (
            <div className="mt-6 flex flex-wrap items-center gap-3">
              {canStart && (
                <Button variant="primary" iconStart={FileText} loading={starting} onClick={() => void start()}>
                  {startLabel}
                </Button>
              )}
              {failed && (
                <Button variant="primary" iconStart={RotateCcw} loading={starting} onClick={() => void start()}>
                  Try again
                </Button>
              )}
              {error && !canStart && !failed && (
                <Button variant="secondary" iconStart={RotateCcw} loading={checking} onClick={() => void poll(genRef.current)}>
                  Check again
                </Button>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
