"use client";

import { cloneElement, type ReactElement } from "react";
import { FieldError } from "./FieldError";
import { cn } from "@/lib/utils";

export interface FieldCounter {
  value: number;
  max: number;
  /** Fraction of `max` at which the counter turns danger. Default 0.95. */
  warnAt?: number;
}

export interface FieldProps {
  /** The control's id; the label points at it. */
  id: string;
  /** Always visible. Sentence case. */
  label: string;
  hint?: string;
  error?: string | null;
  counter?: FieldCounter;
  /** Adds "(required)" to the label text and aria-required to the control. */
  required?: boolean;
  /** One control: Input, textarea or select. Field sets its id and aria attributes. */
  children: ReactElement<ControlProps>;
  className?: string;
}

interface ControlProps {
  id?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean | "true" | "false";
  "aria-required"?: boolean | "true" | "false";
}

const numberFormat = new Intl.NumberFormat("en-US");

function counterText({ value, max }: FieldCounter): string {
  if (value > max) {
    const over = value - max;
    return `${numberFormat.format(over)} character${over === 1 ? "" : "s"} over`;
  }
  return `${numberFormat.format(value)} / ${numberFormat.format(max)}`;
}

/** Label, control, hint, counter and error, wired for assistive technology. */
export function Field({ id, label, hint, error, counter, required = false, children, className }: FieldProps) {
  const hintId = `${id}-hint`;
  const counterId = `${id}-counter`;
  const errorId = `${id}-error`;
  const hasError = typeof error === "string" && error.length > 0;

  const describedBy =
    [
      children.props["aria-describedby"],
      hint ? hintId : undefined,
      counter ? counterId : undefined,
      hasError ? errorId : undefined,
    ]
      .filter(Boolean)
      .join(" ") || undefined;

  const control = cloneElement(children, {
    id,
    "aria-describedby": describedBy,
    "aria-invalid": hasError ? true : undefined,
    "aria-required": required ? true : undefined,
  });

  const warn = counter ? counter.value >= counter.max * (counter.warnAt ?? 0.95) : false;

  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block font-body text-label text-graphite">
        {label}
        {required && " (required)"}
      </label>
      {control}
      {hint && (
        <p id={hintId} className="mt-1 font-body text-xs text-graphite">
          {hint}
        </p>
      )}
      {counter && (
        <p id={counterId} className={cn("mt-1 font-body text-xs", warn ? "text-danger" : "text-graphite")}>
          {counterText(counter)}
        </p>
      )}
      {hasError && <FieldError id={errorId}>{error}</FieldError>}
    </div>
  );
}
