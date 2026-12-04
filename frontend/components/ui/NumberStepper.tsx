"use client";

import { useId, useState, type ChangeEvent, type KeyboardEvent } from "react";
import { Minus, Plus } from "lucide-react";
import { Button } from "./Button";
import { cn } from "@/lib/utils";

export interface NumberStepperProps {
  /** Visible label, sentence case, e.g. "LinkedIn posts per week". */
  label: string;
  /** What is counted, used to name the buttons: "Fewer {thing}", "More {thing}". */
  thing: string;
  value: number;
  onChange: (value: number) => void;
  min: number;
  max: number;
  step?: number;
  /** Defaults to "{min} to {max}". */
  hint?: string;
  disabled?: boolean;
  /** The input's id. Generated when omitted. */
  id?: string;
  className?: string;
}

function clamp(n: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, n));
}

// At a limit the button stays focusable (aria-disabled) but looks inert and
// ignores presses; override the secondary hover inversion.
const AT_LIMIT_CLASSES = "opacity-40 cursor-not-allowed hover:bg-transparent hover:text-ink";

/**
 * A labelled number input with 44x44 Fewer and More buttons (kit 4.11).
 * A typed value is applied on blur or Enter, clamped to the range. Button
 * presses and clamping are announced through a polite status region.
 */
export function NumberStepper({
  label,
  thing,
  value,
  onChange,
  min,
  max,
  step = 1,
  hint,
  disabled = false,
  id,
  className,
}: NumberStepperProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const hintId = `${inputId}-hint`;
  // The text being typed; null when the input shows `value`.
  const [draft, setDraft] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");

  const atMin = value <= min;
  const atMax = value >= max;

  function press(delta: number) {
    if (disabled || (delta < 0 ? atMin : atMax)) return;
    const next = clamp(value + delta, min, max);
    setAnnouncement(`${next} ${thing}`);
    onChange(next);
  }

  function handleChange(e: ChangeEvent<HTMLInputElement>) {
    setDraft(e.target.value);
  }

  function commit() {
    if (draft === null) return;
    const text = draft.trim();
    const n = Number(text);
    setDraft(null);
    if (text === "" || !Number.isFinite(n)) return;
    const rounded = Math.round(n);
    const next = clamp(rounded, min, max);
    if (next !== rounded) {
      setAnnouncement(`Set to ${next}, the ${next === max ? "most" : "fewest"} allowed.`);
    }
    if (next !== value) onChange(next);
  }

  function handleKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter") {
      // Never submit a surrounding form from here.
      e.preventDefault();
      commit();
    }
  }

  return (
    <div className={cn("flex flex-col gap-1", className)}>
      <label htmlFor={inputId} className="font-body text-label text-graphite">
        {label}
      </label>
      <div className="flex items-center gap-2">
        <Button
          variant="secondary"
          iconOnly
          aria-label={`Fewer ${thing}`}
          iconStart={Minus}
          disabled={disabled}
          aria-disabled={!disabled && atMin ? true : undefined}
          className={cn(!disabled && atMin && AT_LIMIT_CLASSES)}
          onClick={() => press(-step)}
        />
        <input
          id={inputId}
          type="number"
          inputMode="numeric"
          min={min}
          max={max}
          step={step}
          value={draft ?? String(value)}
          onChange={handleChange}
          onBlur={commit}
          onKeyDown={handleKeyDown}
          disabled={disabled}
          aria-describedby={hintId}
          className={cn(
            "h-11 w-14 rounded-none border border-ink bg-white text-center font-body text-sm text-ink",
            "[appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none",
            "disabled:opacity-40"
          )}
        />
        <Button
          variant="secondary"
          iconOnly
          aria-label={`More ${thing}`}
          iconStart={Plus}
          disabled={disabled}
          aria-disabled={!disabled && atMax ? true : undefined}
          className={cn(!disabled && atMax && AT_LIMIT_CLASSES)}
          onClick={() => press(step)}
        />
      </div>
      <p id={hintId} className="font-body text-xs text-graphite">
        {hint ?? `${min} to ${max}`}
      </p>
      <p role="status" aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </div>
  );
}
