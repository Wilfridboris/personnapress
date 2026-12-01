"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { ArrowRight, Gauge, RotateCcw } from "lucide-react";
import {
  allowanceState,
  CHOOSE_PLAN_HREF,
  clippingUsageApi,
  formatMinutes,
  formatResetDate,
  type AllowanceState,
  type ClippingUsage as Usage,
  type ClippingUsageApi,
} from "@/lib/clipping/usageApi";

interface ClippingUsageProps {
  api?: ClippingUsageApi;
  /** Change it to load the usage again (for example after a transcription finishes). */
  refreshKey?: number | string;
}

const BUTTON =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";

const STATE_NOTE: Record<AllowanceState, string | null> = {
  unlimited: null,
  ok: null,
  near: "Nearly used for this month.",
  at: "Used up for this month.",
};

function Allowance({
  label,
  meterLabel,
  used,
  limit,
  summary,
  extra,
  state,
  share,
}: {
  share: number;
  label: string;
  meterLabel: string;
  used: number;
  limit: number | null;
  summary: string;
  extra?: string | null;
  state: AllowanceState;
}) {
  const note = STATE_NOTE[state];
  return (
    <div className="mt-5" data-state={state}>
      <p className="text-sm font-semibold text-ink">{label}</p>
      <p className="mt-1 text-sm text-pretty text-graphite">{summary}</p>
      {limit !== null && limit > 0 && (
        <meter
          aria-label={meterLabel}
          min={0}
          max={limit}
          low={limit * share}
          high={limit * 0.999}
          optimum={0}
          value={Math.min(used, limit)}
          aria-valuetext={summary}
          className="mt-2 block h-3 w-full"
        />
      )}
      {extra && <p className="mt-1 text-sm text-graphite">{extra}</p>}
      {note && (
        <p className={`mt-1 text-sm ${state === "at" ? "font-semibold text-ink" : "text-ink"}`}>{note}</p>
      )}
    </div>
  );
}

/**
 * This month's clipping usage for the signed-in user (Story 31.11), for the
 * Clips area to mount (Story 31.12): transcription minutes and clip
 * suggestion runs as text plus a native meter, the reset date, the longest
 * recording the plan takes, a per-Client breakdown and a link to choose a plan.
 */
export function ClippingUsage({ api = clippingUsageApi, refreshKey }: ClippingUsageProps) {
  const headingId = useId();
  const [usage, setUsage] = useState<Usage | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const genRef = useRef(0);

  const load = useCallback(async () => {
    const gen = ++genRef.current;
    setLoading(true);
    setFailed(false);
    try {
      const next = await api.usage();
      if (gen !== genRef.current) return;
      setUsage(next);
    } catch {
      if (gen !== genRef.current) return;
      setFailed(true);
    } finally {
      if (gen === genRef.current) setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    void load();
    return () => {
      genRef.current += 1;
    };
  }, [load, refreshKey]);

  const t = usage?.transcription;
  const s = usage?.suggestions;
  const share = usage?.near_limit_share ?? 0.8;
  const tHeld = t ? t.used_seconds + t.reserved_seconds : 0;
  const tState = t ? allowanceState(tHeld, t.limit_seconds, share) : "ok";
  const sState = s ? allowanceState(s.used_runs, s.limit_runs, share) : "ok";
  const tight = tState === "near" || tState === "at" || sState === "near" || sState === "at";
  const closed = usage?.plan === "lapsed" || usage?.plan === "unverified";
  const showUpgrade = !!usage && (tight || closed || usage.plan === "trial");
  const upgradeHref =
    usage && /^\/(?![/\\])/.test(usage.upgrade_url) ? usage.upgrade_url : CHOOSE_PLAN_HREF;

  let line: string;
  if (loading && !usage) line = "Loading usage.";
  else if (failed && !usage) line = "Usage not available.";
  else if (usage) {
    const label = usage.plan_label ? usage.plan_label.charAt(0).toUpperCase() + usage.plan_label.slice(1) : "Your plan";
    line = `${label}. Resets on ${formatResetDate(usage.resets_on)}.`;
  }
  else line = "";

  return (
    <section
      aria-labelledby={headingId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
    >
      <div className="flex items-start gap-4">
        <Gauge className="mt-0.5 size-6 shrink-0 text-ink" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h2 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
            Clipping this month
          </h2>
          <p role="status" aria-live="polite" className="mt-3 max-w-full font-mono text-sm text-pretty text-graphite">
            {line}
          </p>

          {failed && !usage && (
            <div className="mt-4">
              <p role="alert" className="text-sm text-pretty text-ink">
                Your clipping usage could not be loaded. Check your connection and try again.
              </p>
              <button
                type="button"
                disabled={loading}
                onClick={() => void load()}
                className={`${BUTTON} mt-4 bg-paper text-ink hover:bg-ink hover:text-paper`}
              >
                <RotateCcw className="size-4" aria-hidden="true" />
                Check again
              </button>
            </div>
          )}

          {usage && t && s && (
            <>
              {closed && (
                <p role="alert" className="mt-4 text-sm text-pretty text-ink">
                  {usage.plan === "unverified"
                    ? "We could not check your plan just now, so new transcriptions and clip suggestions are paused. Try again in a few minutes."
                    : "Your subscription is not active, so new transcriptions and clip suggestions are paused."}
                </p>
              )}
              <Allowance
                share={share}
                label="Transcription"
                meterLabel="Transcription time used this month"
                used={tHeld}
                limit={t.limit_seconds}
                state={tState}
                summary={
                  t.limit_seconds === null
                    ? `${formatMinutes(tHeld, true)} used. No monthly limit.`
                    : `${formatMinutes(tHeld, true)} used of ${formatMinutes(t.limit_seconds)}, ${formatMinutes(t.remaining_seconds ?? 0)} left.`
                }
                extra={
                  t.reserved_seconds > 0
                    ? `Includes ${formatMinutes(t.reserved_seconds, true)} held for transcriptions still running.`
                    : null
                }
              />
              <Allowance
                share={share}
                label="Clip suggestions"
                meterLabel="Clip suggestion runs used this month"
                used={s.used_runs}
                limit={s.limit_runs}
                state={sState}
                summary={
                  s.limit_runs === null
                    ? `${s.used_runs} ${s.used_runs === 1 ? "run" : "runs"} used. No monthly limit.`
                    : `${s.used_runs} of ${s.limit_runs} ${s.limit_runs === 1 ? "run" : "runs"} used, ${s.remaining_runs ?? 0} left.`
                }
              />
              <p className="mt-5 text-sm text-graphite">
                Recordings can be up to {formatMinutes(usage.max_recording_seconds)} long on your plan.
              </p>

              {usage.clients.length > 0 && (
                <details className="mt-5 border-t-[1.5px] border-ink pt-4">
                  <summary className="flex min-h-11 cursor-pointer items-center text-sm font-semibold text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink">
                    By Client
                  </summary>
                  <ul className="mt-2 space-y-2">
                    {usage.clients.map((c) => (
                      <li key={c.client_id ?? "deleted"} className="text-sm text-graphite">
                        <span className="font-medium text-ink">{c.client_name ?? "Deleted Clients"}</span>
                        {": "}
                        {c.recordings} {c.recordings === 1 ? "recording" : "recordings"},{" "}
                        {formatMinutes(c.transcribed_seconds, true)} transcribed,{" "}
                        {c.suggestion_runs} suggestion {c.suggestion_runs === 1 ? "run" : "runs"}
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {showUpgrade && (
                <Link
                  href={upgradeHref}
                  className={`${BUTTON} mt-6 bg-ink text-paper hover:bg-paper hover:text-ink`}
                >
                  Choose a plan
                  <ArrowRight className="size-4" aria-hidden="true" />
                </Link>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
