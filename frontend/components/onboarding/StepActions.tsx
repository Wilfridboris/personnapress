"use client";

import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { SkipLink } from "./SkipLink";

interface Props {
  /** Shown from step 2: returns to the previous step. */
  onBack?: () => void;
  /** "Skip this step" (steps 2 and 3): goes to the next step. */
  onSkip?: () => void;
  /** "Finish later": every step. */
  onFinishLater: () => void;
  /** True while Finish later is working, so it is not pressed twice. */
  finishing?: boolean;
}

/** The one row of step actions under every onboarding step. */
export function StepActions({ onBack, onSkip, onFinishLater, finishing = false }: Props) {
  return (
    <div className="mt-6 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      {onBack ? (
        <Button type="button" variant="quiet" size="sm" iconStart={ArrowLeft} onClick={onBack} className="-ml-3">
          Back
        </Button>
      ) : (
        <span aria-hidden="true" />
      )}
      <div className="flex flex-wrap items-center gap-x-4">
        {onSkip && <SkipLink onClick={onSkip}>Skip this step</SkipLink>}
        <SkipLink onClick={onFinishLater} busy={finishing}>
          Finish later
        </SkipLink>
      </div>
    </div>
  );
}
