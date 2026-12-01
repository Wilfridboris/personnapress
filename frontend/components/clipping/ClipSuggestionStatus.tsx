"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { ArrowRight, RotateCcw, Scissors } from "lucide-react";
import { APIError } from "@/lib/api";
import { CHOOSE_PLAN_HREF, limitRefusal, resetSentence, type LimitRefusal } from "@/lib/clipping/usageApi";
import {
  clipsApi,
  isSuggestionRunning,
  suggestionLine,
  type ClipsApi,
  type SuggestionStatus as Status,
} from "@/lib/clipping/clipsApi";

interface ClipSuggestionStatusProps {
  clientId: string;
  recordingId: string;
  api?: ClipsApi;
  /** Poll interval while a run is active, in milliseconds. */
  pollMs?: number;
  /** Called once per finished run (31.5 reloads the clip list). */
  onComplete?: (status: Status) => void;
}

const BUTTON =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";

const LOAD_ERROR = "The clip suggestion status could not be loaded. Check your connection and try again.";

/**
 * Clip suggestion status for one recording (Story 31.4), mounted by the clip
 * review (31.5) and the Clips area (31.12). Starts, retries or repeats a
 * suggestion run, follows it in a bounded status line, and shows a plain
 * reason when it stops.
 */
export function ClipSuggestionStatus({
  clientId,
  recordingId,
  api = clipsApi,
  pollMs = 3000,
  onComplete,
}: ClipSuggestionStatusProps) {
  const headingId = useId();
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** Story 31.11: a plan-limit refusal keeps its reset date and upgrade link. */
  const [refusal, setRefusal] = useState<LimitRefusal | null>(null);
  const [starting, setStarting] = useState(false);
  const [checking, setChecking] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lineRef = useRef<HTMLParagraphElement>(null);
  /** Bumped per recording and on unmount; a response from an older generation is ignored. */
  const genRef = useRef(0);
  const statusRef = useRef<Status | null>(null);
  const failuresRef = useRef(0);
  /** Job ids already reported through `onComplete` (a completed run seen on load is not reported). */
  const notifiedRef = useRef<Set<string>>(new Set());
  const sawRunningRef = useRef(false);
  const onCompleteRef = useRef(onComplete);
  const pollRef = useRef<(gen: number, keepError?: boolean) => Promise<void>>(async () => {});

  useEffect(() => {
    onCompleteRef.current = onComplete;
  }, [onComplete]);

  const schedule = useCallback((gen: number, delay: number) => {
    if (timerRef.current) clearTimeout(timerRef.current);
    const tick = () => {
      if (gen !== genRef.current) return;
      // Pause while the tab is hidden; check again a moment later.
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        timerRef.current = setTimeout(tick, delay);
        return;
      }
      void pollRef.current(gen);
    };
    timerRef.current = setTimeout(tick, delay);
  }, []);

  const apply = useCallback((next: Status, keepError = false) => {
    statusRef.current = next;
    failuresRef.current = 0;
    setStatus(next);
    if (!keepError) {
      setError(null);
      setRefusal(null);
    }
    if (isSuggestionRunning(next)) sawRunningRef.current = true;
    if (
      next.job_status === "complete" &&
      next.job_id &&
      sawRunningRef.current &&
      !notifiedRef.current.has(next.job_id)
    ) {
      notifiedRef.current.add(next.job_id);
      onCompleteRef.current?.(next);
    }
  }, []);

  const poll = useCallback(
    async (gen: number, keepError = false) => {
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = null;
      setChecking(true);
      try {
        const next = await api.suggestionStatus(clientId, recordingId);
        if (gen !== genRef.current) return;
        apply(next, keepError);
        if (isSuggestionRunning(next)) schedule(gen, pollMs);
      } catch {
        if (gen !== genRef.current) return;
        if (!keepError) {
          setError(LOAD_ERROR);
          setRefusal(null);
        }
        // Keep following a run through a network blip, backing off up to 30 seconds.
        if (isSuggestionRunning(statusRef.current)) {
          failuresRef.current += 1;
          schedule(gen, Math.min(30_000, pollMs * 2 ** failuresRef.current));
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
    sawRunningRef.current = false;
    void poll(gen);
    return () => {
      genRef.current += 1;
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = null;
    };
  }, [poll]);

  async function start() {
    const gen = genRef.current;
    setStarting(true);
    try {
      const next = await api.startSuggestions(clientId, recordingId);
      if (gen !== genRef.current) return;
      sawRunningRef.current = true;
      apply(next);
      lineRef.current?.focus(); // the button that had focus is gone
      if (isSuggestionRunning(next)) schedule(gen, pollMs);
    } catch (err) {
      if (gen !== genRef.current) return;
      // Server refusals carry a plain message; anything else (offline) gets ours.
      setRefusal(limitRefusal(err));
      setError(
        err instanceof APIError && err.message
          ? err.message
          : "Finding clips could not start. Check your connection and try again.",
      );
      void poll(gen, true); // the state may have moved on; keep the reason on screen
    } finally {
      if (gen === genRef.current) setStarting(false);
    }
  }

  const running = isSuggestionRunning(status);
  const failed = status?.job_status === "failed";
  const ready = Boolean(status?.suggestions_available) && !running;
  const atLimit = status?.runs_limit != null && status.runs_used >= status.runs_limit;
  // A failed run can resume without a new run being counted, so Try again stays
  // available at the limit; the server answers with a plain reason if it cannot.
  const canStart = ready && (!atLimit || failed);
  const percent =
    running && status && status.windows_total > 1
      ? Math.round((status.windows_done / status.windows_total) * 100)
      : null;
  // Story 31.11: a refusal decides the link (none when the plan could not be
  // read); otherwise the at-limit line links to choosing a plan.
  const planHref = error && refusal ? refusal.upgradeHref : atLimit && ready ? CHOOSE_PLAN_HREF : null;
  const startLabel = failed ? "Try again" : status?.job_status === "complete" ? "Find clips again" : "Find clips";
  const StartIcon = failed ? RotateCcw : Scissors;

  return (
    <section
      aria-labelledby={headingId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
    >
      <div className="flex items-start gap-4">
        <Scissors className="mt-0.5 size-6 shrink-0 text-ink" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h2 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
            Clip suggestions
          </h2>

          <p
            ref={lineRef}
            tabIndex={-1}
            role="status"
            aria-live="polite"
            className="mt-3 max-w-full font-mono text-pretty [overflow-wrap:anywhere] text-sm text-graphite focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
          >
            {error && !status ? "Status not available." : suggestionLine(status)}
          </p>

          {percent !== null && (
            <div
              role="progressbar"
              aria-label="Clip suggestion progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
              aria-valuetext={`${status?.windows_done ?? 0} of ${status?.windows_total ?? 0} parts read`}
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
              You can leave this page. Suggestions keep coming and appear here when they are ready.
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

          {error && refusal && resetSentence(refusal, "Your runs reset on") && (
            <p className="mt-3 text-sm text-graphite">{resetSentence(refusal, "Your runs reset on")}</p>
          )}

          {status && status.runs_limit != null && ready && (
            <p className="mt-3 text-sm text-pretty text-graphite">
              {atLimit
                ? status.runs_limit === 0
                  ? "Clip suggestions are not available on your account right now."
                  : `You have used all ${status.runs_limit} clip suggestion ${status.runs_limit === 1 ? "run" : "runs"} on your plan this month.`
                : `${status.runs_used} of ${status.runs_limit} suggestion runs used this month.`}
            </p>
          )}

          {planHref && (
            <Link
              href={planHref}
              className={`${BUTTON} mt-3 bg-paper text-ink hover:bg-ink hover:text-paper`}
            >
              Choose a plan
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          )}

          {(ready || (error && !status)) && (
            <div className="mt-6 flex flex-wrap items-center gap-3">
              {canStart && (
                <button
                  type="button"
                  disabled={starting}
                  onClick={() => void start()}
                  className={`${BUTTON} bg-ink text-paper hover:bg-paper hover:text-ink`}
                >
                  <StartIcon className="size-4" aria-hidden="true" />
                  {startLabel}
                </button>
              )}
              {error && !status && (
                <button
                  type="button"
                  disabled={checking}
                  onClick={() => void poll(genRef.current)}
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
