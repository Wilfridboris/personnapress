"use client";

import { useEffect, useRef, useState, type ComponentType } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/Button";
import { AddMediaStep } from "@/components/media/AddMediaStep";
import { MediaStepper, type MediaStep } from "@/components/media/MediaStepper";
import { useMediaStaging, type MediaStaging } from "@/hooks/useMediaStaging";

export const MEDIA_FLOW_PATH = "/campaigns/new/media";

/** What step 2 ("Choose where it goes", s30) is given when it mounts in the flow. */
export interface MediaStepTwoProps {
  clientId: string;
  /** The batch: `readyTokens` (upload order), `readyItems` (name, kind, previewUrl, video facts), `markExpired`, `clear`. */
  staging: MediaStaging;
  /** Back to step 1, files kept. */
  onBack: () => void;
  /** Focus target for the step heading (set on the step's h2, `tabIndex={-1}`). */
  headingRef: React.Ref<HTMLHeadingElement>;
  /** Polite screen reader announcement. */
  announce: (message: string) => void;
}

export interface MediaFlowProps {
  clientId: string;
  /** From `?step=2` (the OAuth return); falls back to step 1 when nothing is staged. */
  initialStep?: MediaStep;
  /** Step 2, added by s30. Without it a holding message shows. */
  StepTwo?: ComponentType<MediaStepTwoProps>;
}

interface Message {
  id: number;
  text: string;
}

/**
 * The "Post my media" flow for one Client (kit 5.3). Holds the step, the staged
 * batch (`useMediaStaging`, kept in sessionStorage) and the live region. Key it
 * by Client id so a Client switch starts from that Client's own batch.
 */
export function MediaFlow({ clientId, initialStep = 1, StepTwo }: MediaFlowProps) {
  const router = useRouter();
  const [messages, setMessages] = useState<Message[]>([]);
  const messageSeq = useRef(0);
  const announce = (text: string) => {
    messageSeq.current += 1;
    const id = messageSeq.current;
    setMessages((list) => [...list.slice(-4), { id, text }]);
  };
  const staging = useMediaStaging(clientId, { announce });
  const [step, setStep] = useState<MediaStep>(() =>
    initialStep === 2 && staging.canContinue ? 2 : 1,
  );
  const headingRef = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);

  // After a step change, focus moves to the new step's heading.
  useEffect(() => {
    if (!moved.current) return;
    headingRef.current?.focus();
  }, [step]);

  function goTo(next: MediaStep) {
    moved.current = true;
    setStep(next);
    // The step lives in the address, so a reload stays on it.
    router.replace(next === 2 ? `${MEDIA_FLOW_PATH}?step=2` : MEDIA_FLOW_PATH, { scroll: false });
  }

  return (
    <div className="space-y-8">
      <MediaStepper current={step} />

      {step === 1 ? (
        <AddMediaStep ref={headingRef} staging={staging} onContinue={() => goTo(2)} />
      ) : StepTwo ? (
        <StepTwo clientId={clientId} staging={staging} onBack={() => goTo(1)} headingRef={headingRef} announce={announce} />
      ) : (
        <section aria-labelledby="media-step-2-heading" className="space-y-4">
          <h2
            id="media-step-2-heading"
            ref={headingRef}
            tabIndex={-1}
            className="font-body text-base font-semibold text-ink focus:outline-none"
          >
            Choose where it goes
          </h2>
          <p className="text-sm text-graphite">Choosing platforms is not available yet.</p>
          <Button variant="secondary" onClick={() => goTo(1)}>
            Back
          </Button>
        </section>
      )}

      <div role="status" aria-live="polite" aria-atomic="false" className="sr-only" data-testid="media-flow-status">
        {messages.map((m) => (
          <p key={m.id}>{m.text}</p>
        ))}
      </div>
    </div>
  );
}
