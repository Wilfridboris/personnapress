"use client";

import { X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { MediaThumb } from "@/components/ui/MediaThumb";
import type { StagedMediaItem } from "@/hooks/useMediaStaging";

export interface StagedMediaListProps {
  items: StagedMediaItem[];
  onRetry: (key: string) => void;
  onRemove: (key: string) => void;
}

/** The status line under a thumb: the failure reason, or what is happening. */
export function stagedStatusLine(item: StagedMediaItem): string | null {
  switch (item.state) {
    case "failed":
      return item.error ?? "The upload did not finish.";
    case "processing":
      return "Checking the video";
    case "uploading":
      return item.progress === null ? "Uploading" : `Uploading, ${item.progress}%`;
    default:
      return null;
  }
}

/** One `MediaThumb md` per file, in upload order, with its progress, reason, Retry and Remove. */
export function StagedMediaList({ items, onRetry, onRemove }: StagedMediaListProps) {
  if (!items.length) return null;
  return (
    <ul aria-label="Your media" className="grid grid-cols-[repeat(auto-fill,minmax(7.5rem,1fr))] gap-4">
      {items.map((item, index) => {
        const status = stagedStatusLine(item);
        return (
          <li key={item.key} data-staged-item={item.state} className="flex min-w-0 flex-col gap-1.5">
            <MediaThumb
              kind={item.kind}
              src={item.previewUrl}
              index={index + 1}
              total={items.length}
              labelled
              size="md"
              state={item.state}
              progress={item.progress}
              durationSeconds={item.durationSeconds}
              onRetry={item.state === "failed" && item.retryable ? () => onRetry(item.key) : undefined}
            />
            <div className="flex min-w-0 items-start gap-1">
              <p className="min-w-0 flex-1 truncate pt-1 text-xs text-ink" title={item.name}>
                {item.name}
              </p>
              <Button
                variant="quiet"
                size="sm"
                iconOnly
                aria-label={item.state === "uploading" ? `Cancel and remove ${item.name}` : `Remove ${item.name}`}
                iconStart={X}
                className="-mr-2 -mt-2.5 shrink-0"
                onClick={() => onRemove(item.key)}
              />
            </div>
            {item.state === "failed" && status && <p className="text-xs text-danger text-pretty">{status}</p>}
          </li>
        );
      })}
    </ul>
  );
}
