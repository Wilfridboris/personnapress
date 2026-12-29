"use client";

import { useId } from "react";
import { Sparkles, Upload } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { usePlanBlockedReason } from "@/hooks/useSubscription";

interface MediaTrayHeaderProps {
  headingId: string;
  count: number;
  readOnly: boolean;
  onAdd: () => void;
  onGenerate: () => void;
  isGenerating: boolean;
  /** Why "Generate image" is unavailable, naming the limit that blocks it. */
  generateBlocked?: string;
  /** The monthly allowance; both null when unknown or unlimited. */
  monthlyLeft: number | null;
  monthlyTotal: number | null;
  /** Generations this Campaign has left of its own cap. */
  campaignLeft: number;
  campaignTotal: number;
  /** How long videos are kept, in ink and read with "Add media". */
  videoNotice?: string | null;
  /** The video rules line, shown when the client has a video format. */
  videoGuidance?: string | null;
}

/**
 * "2 of 3 left this month, 1 of 3 for this Campaign" when the Campaign's own
 * cap is in play, "2 of 3 left" otherwise; null when there is nothing to say.
 */
export function generationsLine(
  monthlyLeft: number | null,
  monthlyTotal: number | null,
  campaignLeft: number,
  campaignTotal: number,
): string | null {
  const monthly = monthlyLeft !== null && monthlyTotal !== null ? `${monthlyLeft} of ${monthlyTotal}` : null;
  const campaignCapped = campaignLeft < campaignTotal;
  if (!campaignCapped) return monthly ? `${monthly} left` : null;
  const campaign = `${campaignLeft} of ${campaignTotal}`;
  if (!monthly) return `${campaign} left for this Campaign`;
  return `${monthly} left this month, ${campaign} for this Campaign`;
}

/** "Media", the item count, and "Add media" and "Generate image" (kit 6.2). */
export function MediaTrayHeader({
  headingId,
  count,
  readOnly,
  onAdd,
  onGenerate,
  isGenerating,
  generateBlocked,
  monthlyLeft,
  monthlyTotal,
  campaignLeft,
  campaignTotal,
  videoNotice,
  videoGuidance,
}: MediaTrayHeaderProps) {
  const noticeId = useId();
  const left = generationsLine(monthlyLeft, monthlyTotal, campaignLeft, campaignTotal);
  // A trial that ended, a payment due or a canceled plan cannot generate (s37).
  const planBlocked = usePlanBlockedReason();
  return (
    <>
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex items-baseline gap-3">
        <h2 id={headingId} tabIndex={-1} className="font-body text-base font-semibold text-ink focus:outline-none">
          Media
        </h2>
        <p className="text-xs text-graphite">{count === 1 ? "1 item" : `${count} items`}</p>
      </div>
      {!readOnly && (
        <div className="flex flex-wrap items-start gap-3">
          <Button variant="secondary" size="sm" iconStart={Upload} onClick={onAdd} aria-describedby={videoNotice ? noticeId : undefined}>
            Add media
          </Button>
          <div className="flex items-start gap-2">
            <Button
              variant="secondary"
              size="sm"
              iconStart={Sparkles}
              onClick={onGenerate}
              loading={isGenerating}
              loadingLabel="Generating"
              disabledReason={planBlocked ?? generateBlocked}
            >
              Generate image
            </Button>
            {left && <span className="pt-2 text-xs text-graphite md:pt-1.5">{left}</span>}
          </div>
        </div>
      )}
    </div>
    {videoNotice && <p id={noticeId} className="mt-2 text-sm text-ink text-pretty">{videoNotice}</p>}
    {videoGuidance && <p className="mt-2 text-xs text-graphite">{videoGuidance}</p>}
    </>
  );
}
