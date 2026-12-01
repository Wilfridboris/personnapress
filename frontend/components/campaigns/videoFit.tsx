import { CheckCircle2, Info, XCircle } from "lucide-react";
import { formatBytes, formatLength } from "@/components/campaigns/CampaignVideoPanel";
import type { VideoAsset, VideoFormatFit } from "@/lib/types";

/*
 * Shared video fit helpers (Story 29.10): the leg video picker, the Media
 * Items manager (a Threads Carousel video item) and the preview read the same
 * per-format fit from the API (`VideoAsset.fits`).
 */

export function fitFor(item: VideoAsset, platform: string, postFormat: string): VideoFormatFit | undefined {
  return item.fits.find((fit) => fit.platform === platform && fit.post_format === postFormat);
}

export function FitLine({ fit, formatLabel }: { fit: VideoFormatFit | undefined; formatLabel: string }) {
  if (!fit) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-graphite">
        <Info className="size-3.5 shrink-0" aria-hidden="true" />
        The fit for this {formatLabel} is checked when you publish.
      </p>
    );
  }
  if (fit.blocker) {
    return (
      <p className="flex items-start gap-1.5 text-xs text-graphite">
        <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
        <span>Not available yet. {fit.blocker}</span>
      </p>
    );
  }
  if (fit.fits) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-ink">
        <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" />
        Fits this {formatLabel}.
      </p>
    );
  }
  return (
    <div className="text-xs text-ink">
      <p className="flex items-center gap-1.5 font-medium">
        <XCircle className="size-3.5 shrink-0" aria-hidden="true" />
        Does not fit this {formatLabel}.
      </p>
      <ul className="mt-1 ml-5 list-disc space-y-0.5 text-graphite">
        {fit.messages.map((message) => (
          <li key={message}>{message}</li>
        ))}
      </ul>
    </div>
  );
}

export function videoFacts(item: VideoAsset): string {
  const facts: string[] = [];
  const meta = item.metadata;
  if (meta?.duration_seconds) facts.push(formatLength(meta.duration_seconds));
  if (meta?.width && meta?.height) facts.push(`${meta.width} by ${meta.height}`);
  if (meta?.byte_size) facts.push(formatBytes(meta.byte_size));
  return facts.join(", ");
}
