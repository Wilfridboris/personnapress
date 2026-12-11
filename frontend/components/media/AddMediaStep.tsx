"use client";

import { forwardRef } from "react";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaDropZone } from "@/components/media/MediaDropZone";
import { StagedMediaList } from "@/components/media/StagedMediaList";
import { EXPIRED_MESSAGE } from "@/lib/mediaStagingSession";
import type { MediaStaging } from "@/hooks/useMediaStaging";

export interface AddMediaStepProps {
  staging: MediaStaging;
  onContinue: () => void;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** "2 images and 1 video", counting files that uploaded or are being checked. */
export function stagedCountLine(staging: Pick<MediaStaging, "items">): string | null {
  const held = staging.items.filter((i) => i.state === "ready" || i.state === "processing");
  const images = held.filter((i) => i.kind === "image").length;
  const videos = held.length - images;
  const parts = [images ? plural(images, "image") : null, videos ? plural(videos, "video") : null].filter(Boolean);
  return parts.length ? parts.join(" and ") : null;
}

/** Why Continue is unavailable, or undefined when it is not. */
export function continueReason(staging: Pick<MediaStaging, "canContinue" | "uploadingCount">): string | undefined {
  if (staging.canContinue) return undefined;
  if (staging.uploadingCount > 0) return "Wait for a file to finish uploading.";
  return "Add at least one image or video.";
}

/** The expiry notice for files dropped from the batch. */
export function expiredLine(names: string[]): string {
  if (names.length === 1) return `${names[0]}: ${EXPIRED_MESSAGE}`;
  return `These files expired: ${names.join(", ")}. Add them again.`;
}

/** Step 1 of "Post my media" (kit 5.3): the drop zone, one thumb per file, and Continue. */
export const AddMediaStep = forwardRef<HTMLHeadingElement, AddMediaStepProps>(function AddMediaStep(
  { staging, onContinue },
  headingRef,
) {
  const reason = continueReason(staging);
  const count = stagedCountLine(staging);
  const stillChecking = staging.processingCount > 0;

  return (
    <section aria-labelledby="media-step-1-heading" className="space-y-6">
      <h2
        id="media-step-1-heading"
        ref={headingRef}
        tabIndex={-1}
        className="font-body text-base font-semibold text-ink focus:outline-none"
      >
        Add media
      </h2>

      {staging.expired.length > 0 && (
        <InlineAlert
          tone="act"
          action={{ children: "Dismiss", variant: "quiet", size: "sm", onClick: staging.dismissExpired }}
        >
          {expiredLine(staging.expired)}
        </InlineAlert>
      )}

      <MediaDropZone onFiles={staging.addFiles} />

      <StagedMediaList items={staging.items} onRetry={staging.retry} onRemove={staging.remove} />

      <div className="flex flex-col gap-3 border-t border-border pt-4 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-graphite" aria-live="polite">
          {count
            ? stillChecking
              ? `${count}. Videos keep being checked while you go on.`
              : `${count}.`
            : "Nothing added yet."}
        </p>
        <Button variant="primary" onClick={onContinue} disabledReason={reason} className="w-full sm:w-auto">
          Continue
        </Button>
      </div>
    </section>
  );
});
