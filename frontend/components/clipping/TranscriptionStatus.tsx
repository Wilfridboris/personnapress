"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { FileText, RotateCcw } from "lucide-react";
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
}

const BUTTON =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";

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
}: TranscriptionStatusProps) {
  const headingId = useId();
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const aliveRef = useRef(true);
  const notifiedRef = useRef(false);
  const onTranscribedRef = useRef(onTranscribed);

  useEffect(() => {
    onTranscribedRef.current = onTranscribed;
  }, [onTranscribed]);

  const apply = useCallback((next: Status) => {
    setStatus(next);
    setError(null);
    if (next.transcript_available && !notifiedRef.current) {
      notifiedRef.current = true;
      onTranscribedRef.current?.(next);
    }
  }, []);

  const poll = useCallback(async () => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    try {
      const next = await api.status(clientId, recordingId);
      if (!aliveRef.current) return;
      apply(next);
      if (isTranscriptionRunning(next)) {
        timerRef.current = setTimeout(() => void poll(), pollMs);
      }
    } catch {
      if (aliveRef.current) setError(LOAD_ERROR);
    }
  }, [api, apply, clientId, recordingId, pollMs]);

  useEffect(() => {
    aliveRef.current = true;
    notifiedRef.current = false;
    void poll();
    return () => {
      aliveRef.current = false;
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [poll]);

  async function start() {
    setStarting(true);
    try {
      const next = await api.start(clientId, recordingId);
      if (!aliveRef.current) return;
      apply(next);
      if (isTranscriptionRunning(next)) {
        if (timerRef.current) clearTimeout(timerRef.current);
        timerRef.current = setTimeout(() => void poll(), pollMs);
      }
    } catch (err) {
      if (!aliveRef.current) return;
      const message = err instanceof Error && err.message ? err.message : "";
      setError(message || "Transcription could not start. Try again in a few minutes.");
    } finally {
      if (aliveRef.current) setStarting(false);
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
          <h2 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
            Transcript
          </h2>

          <p role="status" aria-live="polite" className="mt-3 max-w-full truncate font-mono text-sm text-graphite">
            {transcriptionLine(status)}
          </p>

          {percent !== null && (
            <div
              role="progressbar"
              aria-label="Transcription progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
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

          {(canStart || failed || (error && !running)) && (
            <div className="mt-6 flex flex-wrap items-center gap-3">
              {canStart && (
                <button
                  type="button"
                  disabled={starting}
                  onClick={() => void start()}
                  className={`${BUTTON} bg-ink text-paper hover:bg-paper hover:text-ink`}
                >
                  <FileText className="size-4" aria-hidden="true" />
                  Transcribe
                </button>
              )}
              {failed && (
                <button
                  type="button"
                  disabled={starting}
                  onClick={() => void start()}
                  className={`${BUTTON} bg-ink text-paper hover:bg-paper hover:text-ink`}
                >
                  <RotateCcw className="size-4" aria-hidden="true" />
                  Try again
                </button>
              )}
              {error && !canStart && !failed && (
                <button
                  type="button"
                  onClick={() => void poll()}
                  className={`${BUTTON} bg-paper text-ink hover:bg-ink hover:text-paper`}
                >
                  <RotateCcw className="size-4" aria-hidden="true" />
                  Check again
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
