"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { FieldError } from "@/components/ui/FieldError";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { showInBar } from "@/components/campaigns/PublishBar";
import { listNames } from "@/lib/campaignRuns";
import { formatDateTime, timeZoneText } from "@/lib/status";
import { cn } from "@/lib/utils";

/** "2026-06-18T09:00" in local time, the value a datetime-local input takes. */
export function getLocalDateTimeString(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function computePresets(): { label: string; value: string }[] {
  const now = new Date();
  const tomorrow = new Date(now);
  tomorrow.setDate(tomorrow.getDate() + 1);

  const tomorrow9am = new Date(tomorrow);
  tomorrow9am.setHours(9, 0, 0, 0);

  const tomorrow1pm = new Date(tomorrow);
  tomorrow1pm.setHours(13, 0, 0, 0);

  // Next Saturday (if today is Saturday, next week's Saturday)
  const saturday = new Date(now);
  const dayOfWeek = saturday.getDay();
  const daysUntilSat = dayOfWeek === 6 ? 7 : (6 - dayOfWeek);
  saturday.setDate(saturday.getDate() + daysUntilSat);
  saturday.setHours(9, 0, 0, 0);

  // Next Monday. On a Sunday tomorrow is Monday, which would repeat the
  // "Tomorrow 9 AM" preset, so it skips to the Monday after.
  const monday = new Date(now);
  const daysUntilMon = dayOfWeek === 1 ? 7 : dayOfWeek === 0 ? 8 : (1 - dayOfWeek + 7) % 7;
  monday.setDate(monday.getDate() + daysUntilMon);
  monday.setHours(9, 0, 0, 0);

  return [
    { label: "Tomorrow 9 AM", value: getLocalDateTimeString(tomorrow9am) },
    { label: "Tomorrow 1 PM", value: getLocalDateTimeString(tomorrow1pm) },
    { label: "This weekend", value: getLocalDateTimeString(saturday) },
    { label: "Next Monday 9 AM", value: getLocalDateTimeString(monday) },
  ];
}

const NO_TIME = "Choose a time";
const PAST_TIME = "Choose a time in the future";

/** Why this local time cannot be used, if it cannot. */
function timeProblem(value: string): string | undefined {
  if (!value) return NO_TIME;
  return new Date(value) > new Date() ? undefined : PAST_TIME;
}

/** Why the rows cannot be used, by the names of the posts; the missing times first. */
function rowsProblem(rows: ScheduleRow[]): string | undefined {
  const problems = rows.map((row) => ({ name: row.label, problem: row.whenEmpty && !row.value ? undefined : timeProblem(row.value) }));
  const missing = problems.filter((r) => r.problem === NO_TIME).map((r) => r.name);
  const past = problems.filter((r) => r.problem === PAST_TIME).map((r) => r.name);
  if (missing.length > 2) return "Choose a time for each one";
  if (missing.length > 0) return `${listNames(missing)} ${missing.length === 1 ? "needs" : "need"} a time`;
  if (past.length > 2) return "Choose times in the future";
  return past.length > 0
    ? `${listNames(past)} ${past.length === 1 ? "needs a time" : "need times"} in the future`
    : undefined;
}

/** What one time for all means: "All 4 go out Wed 30 Dec 2026, 9:00 AM". */
function allGoOut(rows: ScheduleRow[], at: string): string {
  if (rows.length === 1) return `${rows[0].label} goes out ${at}`;
  return `${rows.length === 2 ? "Both" : `All ${rows.length}`} go out ${at}`;
}

const TIME_INPUT =
  "border-b disabled:opacity-40 border-ink focus:border-b-2 outline-none bg-transparent py-2 max-md:min-h-11 text-sm max-md:text-base text-ink w-full";

/** One destination with its own local time. */
export interface ScheduleRow {
  platform: string;
  /** "Instagram Reel", "Blog". */
  label: string;
  /** The account it goes to, when that says more: "@fernhill". */
  account?: string;
  value: string;
  /** What happens without a time, for a row that does not need one. */
  whenEmpty?: string;
  /** The server's reason why it cannot go out at this time. */
  error?: string;
}

/** "Different times": a time for each destination. */
export interface ScheduleRows {
  on: boolean;
  onToggle: (on: boolean) => void;
  rows: ScheduleRow[];
  onRowChange: (platform: string, value: string) => void;
}

/** The time of one destination. The line under it always says something: the day in words, or what is missing. */
function TimeRow({
  row,
  locked,
  onChange,
}: {
  row: ScheduleRow;
  locked: boolean;
  onChange: (value: string) => void;
}) {
  const id = `schedule-row${useId()}`;
  const problem = timeProblem(row.value);
  const error = row.error ?? (row.value ? problem : undefined);
  return (
    <li>
      <label htmlFor={id} className="mb-1 flex items-center gap-2 text-sm font-medium text-ink">
        <PlatformIcon platform={row.platform} className="size-4 shrink-0" color="mono" aria-hidden="true" />
        <span className="shrink-0">{row.label}</span>
        {row.account ? <span className="truncate font-normal text-graphite">{row.account}</span> : null}
      </label>
      <input
        id={id}
        type="datetime-local"
        data-schedule-row={row.platform}
        value={row.value}
        disabled={locked}
        aria-invalid={error ? true : undefined}
        aria-describedby={`${id}-line`}
        onChange={(e) => onChange(e.target.value)}
        className={TIME_INPUT}
      />
      {error ? (
        <FieldError id={`${id}-line`}>{error}</FieldError>
      ) : (
        <p id={`${id}-line`} className="mt-1 text-[13px] leading-[1.4] text-graphite">
          {row.value ? formatDateTime(new Date(row.value)) : (row.whenEmpty ?? problem)}
        </p>
      )}
    </li>
  );
}

/**
 * Choose when to publish: four presets or a custom local date and time, the
 * time it will run in words, and the browser's zone (Campaign publish bar and
 * the header's "Change time"). With `separate` a switch, "Different times",
 * gives each destination a time of its own (Story 36-6b).
 */
export function SchedulePicker({
  value,
  onChange,
  onConfirm,
  onCancel,
  confirmLabel,
  isSubmitting,
  disabled = false,
  loadingLabel = "Scheduling",
  separate,
  blocked,
  error,
  className,
}: {
  value: string;
  onChange: (v: string) => void;
  onConfirm: () => void;
  onCancel: () => void;
  confirmLabel: string;
  isSubmitting: boolean;
  /** Locks every control while something else runs. */
  disabled?: boolean;
  /** Read while the confirm action runs, for example "Changing time". */
  loadingLabel?: string;
  /** Offers "Different times"; left out where only one thing can have a time. */
  separate?: ScheduleRows;
  /** Why nothing can be scheduled now, whatever the times. */
  blocked?: string;
  /** Why the server refused, when it is not about one of the rows. */
  error?: string | null;
  className?: string;
}) {
  const [showCustom, setShowCustom] = useState(false);
  const inputId = `schedule-datetime${useId()}`;
  const reasonId = `schedule-reason${useId()}`;
  const presets = useMemo(() => computePresets(), []);
  const isPastTime = timeProblem(value) === PAST_TIME;
  // One destination has nothing to differ from.
  const offersSeparate = !!separate && (separate.on || separate.rows.length > 1);
  const perRow = !!separate?.on;
  const reason = blocked ?? (perRow ? rowsProblem(separate.rows) : timeProblem(value));
  // The time cannot change under a request that is sending it.
  const locked = disabled || isSubmitting;

  // On a phone the publish bar is full before the times: opened, or shown another way, they come into view.
  const panelRef = useRef<HTMLDivElement>(null);
  const rowsRef = useRef<HTMLUListElement>(null);
  const presetsRef = useRef<HTMLDivElement>(null);
  const customRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const first = perRow ? rowsRef.current?.querySelector("li") : showCustom ? customRef.current : presetsRef.current;
    if (panelRef.current && first) showInBar(panelRef.current, first);
  }, [perRow, showCustom]);

  return (
    <div ref={panelRef} className={cn("px-6 pt-3 pb-4 max-md:px-4 border-t border-border space-y-3", className)}>
      {offersSeparate ? (
        <button
          type="button"
          role="switch"
          aria-checked={perRow}
          disabled={locked}
          onClick={() => separate.onToggle(!perRow)}
          className={cn(
            "inline-flex min-h-11 items-center gap-3 text-left text-sm text-ink max-md:w-full max-md:justify-between md:min-h-8",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
            "disabled:cursor-not-allowed disabled:opacity-40",
          )}
        >
          Different times
          <span
            aria-hidden="true"
            className={cn(
              "relative inline-flex h-5 w-9 shrink-0 items-center border border-ink motion-safe:transition-colors motion-safe:duration-200",
              perRow ? "bg-ink" : "bg-transparent",
            )}
          >
            <span
              className={cn(
                "inline-block size-3 border border-ink motion-safe:transition-transform motion-safe:duration-200",
                perRow ? "translate-x-5 bg-white" : "translate-x-1 bg-ink",
              )}
            />
          </span>
        </button>
      ) : null}
      {perRow ? (
        <ul ref={rowsRef} aria-label="Times" className="grid gap-x-8 gap-y-4 md:grid-cols-2 xl:grid-cols-3">
          {separate.rows.map((row) => (
            <TimeRow
              key={row.platform}
              row={row}
              locked={locked}
              onChange={(next) => separate.onRowChange(row.platform, next)}
            />
          ))}
        </ul>
      ) : (
        <>
          <div ref={presetsRef} className="flex flex-wrap gap-2">
            {presets.map((p) => (
              <button
                key={p.label}
                type="button"
                disabled={locked}
                onClick={() => { onChange(p.value); setShowCustom(false); }}
                className={cn(
                  "disabled:cursor-not-allowed disabled:opacity-40",
                  "max-md:min-h-11 px-3 py-1.5 text-xs font-mono border transition-colors rounded-none",
                  "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                  value === p.value && !showCustom
                    ? "bg-highlighter border-ink shadow-brutal text-ink"
                    : "bg-paper border-graphite text-ink hover:border-ink",
                )}
              >
                {p.label}
              </button>
            ))}
            <button
              type="button"
              disabled={locked}
              onClick={() => setShowCustom(true)}
              className={cn(
                "disabled:cursor-not-allowed disabled:opacity-40",
                "max-md:min-h-11 px-3 py-1.5 text-xs font-mono border transition-colors rounded-none",
                "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
                showCustom
                  ? "bg-highlighter border-ink shadow-brutal text-ink"
                  : "bg-paper border-graphite text-ink hover:border-ink",
              )}
            >
              Custom
            </button>
          </div>
          {showCustom && (
            <div ref={customRef}>
              <label
                htmlFor={inputId}
                className="mb-1 block text-label text-graphite"
              >
                Schedule date and time
              </label>
              <input
                id={inputId}
                type="datetime-local"
                aria-invalid={isPastTime || undefined}
                value={value}
                disabled={locked}
                onChange={(e) => onChange(e.target.value)}
                className={TIME_INPUT}
              />
            </div>
          )}
          {value && !isPastTime && (
            <p className="text-xs font-medium text-ink">
              {separate && separate.rows.length > 0
                ? allGoOut(separate.rows, formatDateTime(new Date(value)))
                : `Will publish: ${formatDateTime(new Date(value))}`}
            </p>
          )}
        </>
      )}
      <p className="text-xs text-graphite">{timeZoneText()}</p>
      {error ? (
        <p role="alert" className="text-sm text-danger text-pretty">
          {error}
        </p>
      ) : null}
      <div
        data-bar-pinned={separate ? "" : undefined}
        className={cn(
          "space-y-1",
          // In the publish bar, which scrolls when it is taller than the screen: always in view.
          separate && "sticky bottom-0 z-10 -mx-6 -mb-4 bg-paper px-6 pt-2 pb-4 max-md:-mx-4 max-md:border-t max-md:border-border max-md:px-4 max-md:pt-3",
        )}
      >
        <div className="flex items-start gap-3">
          <Button
            onClick={onConfirm}
            loading={isSubmitting}
            loadingLabel={loadingLabel}
            disabled={disabled}
            disabledReason={reason}
            disabledReasonId={reasonId}
          >
            {confirmLabel}
          </Button>
          <Button variant="secondary" disabled={locked} onClick={onCancel}>
            Cancel
          </Button>
        </div>
        {/* A line of its own: next to the button it would push Cancel away. */}
        {reason ? (
          <p id={reasonId} className="text-xs text-graphite">
            {reason}
          </p>
        ) : null}
      </div>
    </div>
  );
}
