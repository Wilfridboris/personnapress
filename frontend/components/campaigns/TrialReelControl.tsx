"use client";

import { useId } from "react";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { cn } from "@/lib/utils";
import { TRIAL_CHOICES, TRIAL_HINT, TRIAL_WHO_CAN } from "@/lib/videoCover";
import type { TrialReelChoice } from "@/lib/types";

export interface TrialReelControlProps {
  value: TrialReelChoice | null;
  /** A save is running: another change waits for it. */
  busy: boolean;
  onChange: (value: TrialReelChoice | null) => void;
}

/**
 * The Trial Reel switch of an Instagram Reel (Story 36-8b) and, while it is
 * on, who shares the Reel with everyone and who can use it. Turning it on
 * starts with the choice in which nothing happens without the customer.
 */
export function TrialReelControl({ value, busy, onChange }: TrialReelControlProps) {
  const uid = useId();
  const on = value !== null;
  return (
    <div className="space-y-3 pt-1">
      <div>
        <label
          className={cn(
            "flex min-h-11 items-center gap-3 text-sm text-ink",
            busy ? "cursor-not-allowed" : "cursor-pointer",
          )}
        >
          <input
            type="checkbox"
            checked={on}
            // Not `disabled`: keyboard focus stays here while the change saves.
            aria-disabled={busy || undefined}
            aria-describedby={on ? `${uid}-hint ${uid}-who` : `${uid}-hint`}
            onChange={(e) => {
              if (!busy) onChange(e.target.checked ? "manual" : null);
            }}
            className={cn(
              "size-4 shrink-0 accent-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
              busy && "opacity-40",
            )}
          />
          Post as a Trial Reel
        </label>
        <p id={`${uid}-hint`} className="-mt-2 pl-7 text-xs text-graphite text-pretty">
          {TRIAL_HINT}
        </p>
      </div>
      {on ? (
        <div className="space-y-2 pl-7">
          <ChoiceGroup
            label="After the trial"
            options={TRIAL_CHOICES}
            value={value}
            onChange={onChange}
            columns={2}
            // Drawn as waiting; the options stay focusable.
            disabled={busy}
          />
          <p id={`${uid}-who`} className="text-xs text-graphite text-pretty">
            {TRIAL_WHO_CAN}
          </p>
        </div>
      ) : null}
    </div>
  );
}
