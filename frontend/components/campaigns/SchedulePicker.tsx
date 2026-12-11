"use client";

import { useId, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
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

/**
 * Choose when to publish: four presets or a custom local date and time, the
 * time it will run in words, and the browser zone (Campaign publish bar and
 * the header's "Change time").
 */
export function SchedulePicker({
  value,
  onChange,
  onConfirm,
  onCancel,
  confirmLabel,
  isSubmitting,
  loadingLabel = "Scheduling",
}: {
  value: string;
  onChange: (v: string) => void;
  onConfirm: () => void;
  onCancel: () => void;
  confirmLabel: string;
  isSubmitting: boolean;
  /** Read while the confirm action runs, for example "Changing time". */
  loadingLabel?: string;
}) {
  const [showCustom, setShowCustom] = useState(false);
  const inputId = `schedule-datetime${useId()}`;
  const presets = useMemo(() => computePresets(), []);
  const userTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const isPastTime = Boolean(value && new Date(value) <= new Date());

  return (
    <div className="px-6 pt-3 pb-4 border-t border-border space-y-3">
      <div className="flex flex-wrap gap-2">
        {presets.map((p) => (
          <button
            key={p.label}
            type="button"
            onClick={() => { onChange(p.value); setShowCustom(false); }}
            className={cn(
              "px-3 py-1.5 text-xs font-mono border transition-colors rounded-none",
              "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
              value === p.value && !showCustom
                ? "bg-highlighter border-ink shadow-brutal text-ink"
                : "bg-paper border-border text-graphite hover:border-ink hover:text-ink",
            )}
          >
            {p.label}
          </button>
        ))}
        <button
          type="button"
          onClick={() => setShowCustom(true)}
          className={cn(
            "px-3 py-1.5 text-xs font-mono border transition-colors rounded-none",
            "focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
            showCustom
              ? "bg-highlighter border-ink shadow-brutal text-ink"
              : "bg-paper border-border text-graphite hover:border-ink hover:text-ink",
          )}
        >
          Custom
        </button>
      </div>
      {showCustom && (
        <div>
          <label
            htmlFor={inputId}
            className="mb-1 block text-label text-graphite"
          >
            Schedule date and time
          </label>
          <input
            id={inputId}
            type="datetime-local"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className="border-b border-ink focus:border-b-2 outline-none bg-transparent py-2 text-sm text-ink w-full"
          />
        </div>
      )}
      {value && !isPastTime && (
        <p className="text-xs font-medium text-ink">
          Will publish:{" "}
          {new Intl.DateTimeFormat(undefined, {
            weekday: "short",
            month: "short",
            day: "numeric",
            year: "numeric",
            hour: "numeric",
            minute: "2-digit",
            hour12: true,
            timeZoneName: "short",
          }).format(new Date(value))}
        </p>
      )}
      <p className="text-xs text-graphite">Schedules in {userTimezone}</p>
      {isPastTime && (
        <p className="text-xs text-danger" role="alert">
          Scheduled time must be in the future.
        </p>
      )}
      <div className="flex gap-3">
        <Button
          onClick={onConfirm}
          loading={isSubmitting}
          loadingLabel={loadingLabel}
          disabledReason={!value ? "Choose a time" : isPastTime ? "Choose a time in the future" : undefined}
        >
          {confirmLabel}
        </Button>
        <Button variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
