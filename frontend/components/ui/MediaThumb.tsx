"use client";

import { CircleAlert, Play, RotateCcw, VideoOff } from "lucide-react";
import { cn } from "@/lib/utils";
import { formatClock } from "@/lib/videoAssets";

export type MediaThumbSize = "xs" | "sm" | "md" | "lg";
export type MediaThumbState = "uploading" | "processing" | "ready" | "failed" | "expired" | "removed";
export type MediaThumbKind = "image" | "video";

export interface MediaThumbProps {
  kind: MediaThumbKind;
  /** The image url. Videos have no stored thumbnail and draw a neutral tile. */
  src?: string | null;
  /** The item's alt text (images) or file name (videos). */
  alt?: string | null;
  /** 1-based place in its list and the list length, for the "no alt text" fallback. */
  index: number;
  total: number;
  /** True when a visible text label next to the thumb already names the item. */
  labelled?: boolean;
  size?: MediaThumbSize;
  state?: MediaThumbState;
  /** Upload percent, 0 to 100, when known. */
  progress?: number | null;
  /** Highlighter tab "Featured" on the top-left corner. */
  featured?: boolean;
  /** Video length, shown as "0:24" on an ink strip. */
  durationSeconds?: number | null;
  /** Shows a Retry button on a failed thumb (md and lg only). */
  onRetry?: () => void;
  /** Replaces the state's own words, e.g. "Upload not finished" for an unchecked upload. */
  statusText?: string;
  className?: string;
}

const SIZE_CLASS: Record<MediaThumbSize, string> = {
  xs: "size-8",
  sm: "size-12",
  md: "size-24",
  lg: "size-40",
};

/**
 * Alt text per kit 4.14: the item's alt; empty only when a visible label
 * names the item; otherwise "Image 3 of 5, no alt text".
 */
export function mediaThumbAlt({
  kind,
  alt,
  index,
  total,
  labelled = false,
}: Pick<MediaThumbProps, "kind" | "alt" | "index" | "total" | "labelled">): string {
  const text = alt?.trim();
  if (text) return text;
  if (labelled) return "";
  return `${kind === "video" ? "Video" : "Image"} ${index} of ${total}, no alt text`;
}

/**
 * One square media thumbnail (kit 4.14): hard 1px ink border, no radius,
 * dashed while something is moving (uploading, processing), danger border
 * when it failed. A video deleted after it was posted is settled: a solid
 * border around a quiet tile that says "Deleted".
 */
export function MediaThumb({
  kind,
  src,
  alt,
  index,
  total,
  labelled = false,
  size = "md",
  state = "ready",
  progress = null,
  featured = false,
  durationSeconds = null,
  onRetry,
  statusText,
  className,
}: MediaThumbProps) {
  const name = mediaThumbAlt({ kind, alt, index, total, labelled });
  const roomy = size === "md" || size === "lg";
  const moving = state === "uploading" || state === "processing";
  const percent = progress === null ? null : Math.max(0, Math.min(100, Math.round(progress)));
  const showImage = kind === "image" && !!src && state !== "uploading" && state !== "failed";
  const stateText =
    statusText && state !== "ready"
      ? statusText
      : state === "uploading"
      ? percent === null
        ? "Uploading"
        : `${percent}%`
      : state === "processing"
        ? "Processing"
        : state === "failed"
          ? "Upload failed"
          : state === "expired"
            ? "Expired"
            : state === "removed"
              ? "Deleted"
              : null;

  return (
    <div
      data-media-thumb={state}
      data-featured={featured || undefined}
      className={cn(
        "relative shrink-0 overflow-hidden rounded-none border bg-paper",
        SIZE_CLASS[size],
        moving ? "border-dashed border-ink" : state === "failed" ? "border-danger" : "border-ink",
        className,
      )}
    >
      {showImage ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={src ?? undefined}
          alt={name}
          className={cn("size-full object-cover", state === "expired" && "opacity-40")}
        />
      ) : (
        <div
          role={name ? "img" : undefined}
          aria-label={name || undefined}
          aria-hidden={name ? undefined : true}
          className="flex size-full items-center justify-center bg-paper text-ink"
        >
          {state === "removed" && (
            <VideoOff
              className={cn("shrink-0 text-graphite", roomy ? "mb-6 size-6" : "size-4")}
              aria-hidden="true"
            />
          )}
          {kind === "video" && state !== "failed" && state !== "removed" && (
            <Play className={cn("shrink-0", roomy ? "size-6" : "size-3.5")} aria-hidden="true" />
          )}
          {state === "failed" && (
            <CircleAlert className={cn("shrink-0 text-danger", roomy ? "size-6" : "size-4")} aria-hidden="true" />
          )}
        </div>
      )}

      {featured && (
        <span
          className={cn(
            "absolute left-0 top-0 border-b border-r border-ink bg-highlighter font-medium text-ink",
            roomy ? "px-1.5 py-0.5 text-xs" : "sr-only",
          )}
        >
          Featured
        </span>
      )}

      {kind === "video" && durationSeconds !== null && durationSeconds > 0 && state !== "failed" && state !== "removed" && (
        <span
          className={cn(
            "absolute bottom-0 right-0 bg-ink font-medium text-white",
            roomy ? "px-1.5 py-0.5 text-xs" : "sr-only",
          )}
        >
          {formatClock(durationSeconds)}
        </span>
      )}

      {stateText && (
        <span
          className={cn(
            roomy
              ? "absolute inset-x-0 top-1/2 -translate-y-1/2 bg-paper/90 py-0.5 text-center text-xs text-ink"
              : "sr-only",
            state === "failed" && "text-danger",
            // Under the crossed-out camera, not over it.
            state === "removed" && roomy && "translate-y-1 bg-transparent",
            // The Retry button carries the failure on roomy thumbs.
            state === "failed" && onRetry && roomy && "sr-only",
          )}
        >
          {stateText}
        </span>
      )}

      {/* A bar only with a known percent (videos); an image says "Uploading". */}
      {state === "uploading" && percent !== null && (
        <span aria-hidden="true" data-upload-bar="" className="absolute inset-x-0 bottom-0 h-1 bg-border">
          <span className="block h-full bg-ink" style={{ width: `${percent}%` }} />
        </span>
      )}

      {state === "failed" && onRetry && roomy && (
        <button
          type="button"
          onClick={onRetry}
          aria-label={name ? `Retry ${name}` : "Retry upload"}
          className="absolute inset-x-0 bottom-0 flex min-h-[44px] items-center justify-center gap-1 border-t border-danger bg-white text-xs text-danger hover:bg-danger-muted"
        >
          <RotateCcw className="size-3.5 shrink-0" aria-hidden="true" />
          Retry
        </button>
      )}
    </div>
  );
}
