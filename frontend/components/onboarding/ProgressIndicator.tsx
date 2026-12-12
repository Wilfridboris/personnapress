import { Check } from "lucide-react";
import { cn } from "@/lib/utils";

export const ONBOARDING_STEP_NAMES = ["Client", "Brand voice", "Notes", "Connect"] as const;

interface Props {
  /** The current step, 1 to 4. */
  step: number;
}

/** One indicator for all four onboarding steps: "2 of 4" plus the step names. */
export function ProgressIndicator({ step }: Props) {
  const total = ONBOARDING_STEP_NAMES.length;
  return (
    <nav aria-label="Onboarding progress" className="mb-6">
      <p className="mb-2 font-body text-label text-graphite">
        <span aria-hidden="true">
          {step} of {total}
        </span>
        <span className="sr-only">
          Step {step} of {total}: {ONBOARDING_STEP_NAMES[step - 1]}
        </span>
      </p>
      <ol className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border">
        {ONBOARDING_STEP_NAMES.map((name, i) => {
          const stepNum = i + 1;
          const done = stepNum < step;
          const current = stepNum === step;
          return (
            <li
              key={name}
              aria-current={current ? "step" : undefined}
              className={cn(
                "-mb-px flex items-center gap-1 border-b-2 py-1.5 font-body text-sm",
                current ? "border-ink font-medium text-ink" : "border-transparent text-graphite"
              )}
            >
              {done && (
                <>
                  <Check className="size-3.5 shrink-0" aria-hidden="true" />
                  <span className="sr-only">Done: </span>
                </>
              )}
              {name}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
