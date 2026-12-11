import { Check } from "lucide-react";
import { cn } from "@/lib/utils";

export type MediaStep = 1 | 2 | 3;

export const MEDIA_STEPS: { step: MediaStep; label: string }[] = [
  { step: 1, label: "Add media" },
  { step: 2, label: "Choose where it goes" },
  { step: 3, label: "Review" },
];

export interface MediaStepperProps {
  current: MediaStep;
  className?: string;
}

/**
 * The "Post my media" steps (kit 5.3): a real sequence, so numbered. The
 * current step carries `aria-current="step"`; finished steps show a check and
 * say "done" to screen readers. Steps are not links: the flow moves forward
 * with its own buttons.
 */
export function MediaStepper({ current, className }: MediaStepperProps) {
  return (
    <nav aria-label="Steps" className={className}>
      <ol className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
        {MEDIA_STEPS.map(({ step, label }, index) => {
          const done = step < current;
          const active = step === current;
          return (
            <li
              key={step}
              aria-current={active ? "step" : undefined}
              data-step={step}
              data-step-state={active ? "current" : done ? "done" : "upcoming"}
              className="flex items-center gap-2"
            >
              <span
                aria-hidden="true"
                className={cn(
                  "flex size-6 shrink-0 items-center justify-center border text-xs font-semibold",
                  active && "border-ink bg-ink text-white",
                  done && "border-ink bg-paper text-ink",
                  !active && !done && "border-border bg-paper text-graphite",
                )}
              >
                {done ? <Check className="size-3.5" aria-hidden="true" /> : step}
              </span>
              <span className={cn(active ? "font-semibold text-ink" : done ? "text-ink" : "text-graphite")}>
                <span className="sr-only">Step {step}: </span>
                {label}
                {done && <span className="sr-only">, done</span>}
              </span>
              {index < MEDIA_STEPS.length - 1 && (
                <span aria-hidden="true" className="ml-1 hidden h-px w-6 bg-border sm:block" />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
