"use client";

import { Film, Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { useCampaignMediaItems } from "@/hooks/useCampaignMedia";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { formatLength } from "@/components/campaigns/CampaignVideoPanel";
import { takesMixedMedia } from "@/lib/types";
import { SlideViewer } from "@/components/campaigns/SlideViewer";
import { PublishReadiness } from "@/components/campaigns/PublishReadiness";
import type { CampaignPostFormatState, CarouselContent, MediaItem, VideoAsset } from "@/lib/types";

const FORMAT_NAMES: Record<string, string> = {
  carousel: "Carousel",
  multi_image: "Multi-image",
  story: "Story",
};

interface MediaFormatPreviewProps {
  campaignId: string;
  platform: string;
  /** Display name of the platform, e.g. "Instagram". */
  platformLabel: string;
  formatState: CampaignPostFormatState;
  /**
   * `full` (read-only or locked) lists every check and the format notes here.
   * `summary` means the editable Media Items manager sits below and already
   * shows the checks, the "not available yet" notice, and the Story text note,
   * so they are not repeated.
   */
  checks?: "full" | "summary";
}

interface PreviewImage {
  id: string;
  item: MediaItem | undefined;
  /** The per-image text for this position (alt text on Instagram and LinkedIn). */
  text: string;
}

function readContent(state: CampaignPostFormatState): CarouselContent {
  const content = (state.content ?? {}) as Partial<CarouselContent>;
  return {
    caption: typeof content.caption === "string" ? content.caption : "",
    slides: Array.isArray(content.slides) ? content.slides : [],
  };
}

const labelClass = "text-[11px] font-mono uppercase tracking-widest text-graphite";

type PoolState = "loading" | "error" | "ready";

function Missing({ className, pool }: { className?: string; pool: PoolState }) {
  return (
    <span
      className={cn(
        "flex items-center justify-center border border-dashed border-border bg-paper text-xs font-mono text-graphite text-center p-2",
        className,
      )}
    >
      {pool === "loading" ? "Loading image" : pool === "error" ? "Images could not load" : "Image unavailable"}
    </span>
  );
}

/**
 * A neutral tile for a video item (Story 29.10): file name and length only.
 * The playable video preview is Story 29.11.
 */
function VideoTile({ video, label, className }: { video: VideoAsset; label: string; className?: string }) {
  const length = video.metadata?.duration_seconds ? formatLength(video.metadata.duration_seconds) : null;
  const name = video.filename || "Video";
  return (
    <span
      role="img"
      aria-label={`${label}: video ${name}${length ? `, ${length}` : ""}`}
      className={cn(
        "flex flex-col items-center justify-center gap-2 border border-border bg-paper text-center p-3",
        className,
      )}
      data-preview-video={video.id}
    >
      <Film className="size-6 text-ink" aria-hidden="true" />
      <span className="text-sm font-medium text-ink break-all">{video.filename || "Video"}</span>
      <span className="text-xs font-mono text-graphite">{length ? `Video, ${length}` : "Video"}</span>
    </span>
  );
}

function CaptionBlock({ label, text, empty }: { label: string; text: string; empty: string }) {
  return (
    <div className="min-w-0">
      <p className={cn(labelClass, "mb-1")}>{label}</p>
      <p className="text-sm font-mono text-ink whitespace-pre-wrap text-pretty break-words">
        {text.trim() ? text : <span className="text-graphite">{empty}</span>}
      </p>
    </div>
  );
}

/**
 * Format-aware Approval Gate preview for image formats (Story 28.11).
 *
 * Shows what each platform will publish, in `media_refs` order: an Instagram
 * Carousel as slides with each image description, an X Multi-image as X's
 * grid, a LinkedIn Multi-image as ordered images with alt text, and an image
 * Story as one 9:16 frame with no caption. Read-only: it edits nothing and
 * polls nothing, so it is safe in every campaign state. Data comes from the
 * post-formats query (passed in) and the media pool query.
 */
export function MediaFormatPreview({
  campaignId,
  platform,
  platformLabel,
  formatState,
  checks = "full",
}: MediaFormatPreviewProps) {
  const { data: poolData, isLoading, isError } = useCampaignMediaItems(campaignId);
  const pool: PoolState = isLoading ? "loading" : isError ? "error" : "ready";
  const poolById = new Map((poolData?.items ?? []).map((item) => [item.id, item]));
  // Story 29.10: a Threads Carousel mixes images and videos. A video item shows
  // a neutral tile (name and length) until the playable preview of Story 29.11.
  const mixed = takesMixedMedia(platform, formatState.post_format);
  const { data: videoData, isLoading: isVideosLoading, isError: isVideosError } = useCampaignVideos(
    campaignId,
    mixed,
  );
  // A selected id found in neither list is unknown until both lists have loaded.
  const mixedPool: PoolState = isLoading || isVideosLoading ? "loading" : isError || isVideosError ? "error" : "ready";
  const videoById = new Map((mixed ? (videoData?.items ?? []) : []).map((video) => [video.id, video]));

  const format = formatState.post_format;
  const formatTitle = `${platformLabel} ${FORMAT_NAMES[format] ?? "post"}`;
  const content = readContent(formatState);
  const refs = formatState.media_refs ?? [];
  const images: PreviewImage[] = refs.map((id, i) => ({
    id,
    item: poolById.get(id),
    text: content.slides?.[i]?.caption ?? "",
  }));
  const total = images.length;
  const userAlt = (image: PreviewImage, i: number) =>
    image.text.trim() || image.item?.alt?.trim() || `Image ${i + 1} of ${total}`;
  const limits = formatState.media_limits ?? null;

  let body;
  if (total === 0) {
    body = (
      <p className="text-sm text-graphite">
        {mixed ? "No images or videos are selected for this post yet." : "No images are selected for this post yet."}
      </p>
    );
  } else if (mixed) {
    // Threads Carousel: ordered items; per-item text is never sent (a note).
    body = (
      <div className="space-y-4">
        <SlideViewer
          key={refs.join(",")}
          label={`${formatTitle} items`}
          itemNoun="Item"
          count={total}
          renderSlide={(i) => {
            const image = images[i];
            const video = image.item ? undefined : videoById.get(image.id);
            return (
              <figure className="border border-ink bg-white shadow-[4px_4px_0px_#111111]">
                {video ? (
                  <VideoTile video={video} label={`Item ${i + 1} of ${total}`} className="w-full aspect-square" />
                ) : image.item ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={image.item.url}
                    alt={image.item.alt?.trim() || `Item ${i + 1} of ${total}`}
                    className="block w-full h-auto max-h-[24rem] object-contain bg-paper"
                  />
                ) : (
                  <Missing className="w-full aspect-square" pool={mixedPool} />
                )}
                {image.text.trim() && (
                  <figcaption className="border-t border-border p-3">
                    <CaptionBlock label="Note (not published)" text={image.text} empty="" />
                  </figcaption>
                )}
              </figure>
            );
          }}
        />
        <CaptionBlock label="Post text" text={content.caption} empty="No post text." />
        {limits?.slide_caption_hint && (
          <p className="flex items-start gap-1.5 text-sm text-graphite text-pretty">
            <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
            {limits.slide_caption_hint}
          </p>
        )}
      </div>
    );
  } else if (format === "story") {
    const image = images[0];
    body = (
      <div className="space-y-3">
        <div
          className="mx-auto w-full max-w-[15rem] aspect-[9/16] border border-ink bg-ink overflow-hidden shadow-[4px_4px_0px_#111111]"
          data-preview-frame="story"
        >
          {image.item ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={image.item.url}
              alt={image.item.alt?.trim() || `${platformLabel} Story image`}
              className="size-full object-contain"
            />
          ) : (
            <Missing className="size-full" pool={pool} />
          )}
        </div>
        {total > 1 && (
          <p className="text-sm text-ink text-pretty">
            {total} images are selected. A Story publishes exactly one image or one video.
          </p>
        )}
        {/* The editable manager below already shows the text note. */}
        {checks === "full" && (
          <p className="flex items-start gap-1.5 text-sm text-graphite text-pretty">
            <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
            {limits?.text_note ||
              `${platformLabel} Stories show no caption. Only the image or video is published.`}
          </p>
        )}
      </div>
    );
  } else if (format === "carousel") {
    body = (
      <div className="space-y-4">
        <SlideViewer
          // A new selection or order starts again at the first image.
          key={refs.join(",")}
          label={`${formatTitle} slides`}
          itemNoun="Image"
          count={total}
          renderSlide={(i) => {
            const image = images[i];
            return (
              <figure className="border border-ink bg-white shadow-[4px_4px_0px_#111111]">
                {image.item ? (
                  // Media keeps its own aspect ratio (it is content, not chrome).
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={image.item.url}
                    alt={userAlt(image, i)}
                    className="block w-full h-auto max-h-[24rem] object-contain bg-paper"
                  />
                ) : (
                  <Missing className="w-full aspect-square" pool={pool} />
                )}
                <figcaption className="border-t border-border p-3">
                  <CaptionBlock
                    label="Image description (alt text)"
                    text={image.text}
                    empty="No image description. None is sent to Instagram with this image."
                  />
                </figcaption>
              </figure>
            );
          }}
        />
        <CaptionBlock label="Caption" text={content.caption} empty="No caption." />
      </div>
    );
  } else if (platform === "x") {
    // X shows up to four images in a fixed grid; per-image text is never sent.
    // The cap comes from the API (media_limits), never from here.
    const xMax = limits?.max_items ?? total;
    const shown = images.slice(0, xMax);
    const shownCount = shown.length;
    const gridShape =
      shownCount === 1
        ? "grid-cols-1 grid-rows-1"
        : shownCount === 2
          ? "grid-cols-2 grid-rows-1"
          : shownCount <= 4
            ? "grid-cols-2 grid-rows-2"
            : "grid-cols-2";
    body = (
      <div className="space-y-3">
        <CaptionBlock label="Post text" text={content.caption} empty="No post text." />
        <ol
          className={cn(
            "grid gap-0.5 border border-ink bg-ink overflow-hidden",
            shownCount <= 4 && "aspect-video",
            gridShape,
          )}
          aria-label={`Images in X order, ${shownCount} in all`}
          data-preview-frame="x-grid"
        >
          {shown.map((image, i) => (
            <li
              key={`${i}-${image.id}`}
              className={cn(
                "relative min-h-0 min-w-0 bg-paper",
                shownCount === 3 && i === 0 && "row-span-2",
                shownCount > 4 && "aspect-square",
              )}
            >
              {image.item ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={image.item.url}
                  alt={image.item.alt?.trim() || `Image ${i + 1} of ${shownCount}`}
                  className="size-full object-cover"
                />
              ) : (
                <Missing className="size-full" pool={pool} />
              )}
              <span className="absolute left-1 top-1 bg-white border border-ink px-1.5 text-[11px] font-mono text-ink">
                {i + 1}
              </span>
            </li>
          ))}
        </ol>
        {total > shownCount && (
          <p className="text-sm text-ink text-pretty" data-testid="x-over-limit">
            {total - shownCount} more {total - shownCount === 1 ? "image is" : "images are"} selected than
            X allows. Only the first {shownCount} are shown.
          </p>
        )}
        {limits?.slide_caption_hint && (
          <p className="flex items-start gap-1.5 text-sm text-graphite text-pretty">
            <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
            {limits.slide_caption_hint}
          </p>
        )}
      </div>
    );
  } else {
    // LinkedIn Multi-image (and any other multi-image): ordered images with alt text.
    body = (
      <div className="space-y-3">
        <CaptionBlock label="Post text" text={content.caption} empty="No post text." />
        <ol className="grid grid-cols-1 sm:grid-cols-2 gap-3" aria-label={`Images in ${platformLabel} order`}>
          {images.map((image, i) => (
            <li key={`${i}-${image.id}`} className="min-w-0 border border-ink bg-white">
              <p className={cn(labelClass, "px-3 pt-2")}>
                Image {i + 1} of {total}
              </p>
              <div className="p-3 pt-2">
                {image.item ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={image.item.url}
                    alt={userAlt(image, i)}
                    className="block w-full h-auto max-h-[16rem] object-contain bg-paper"
                  />
                ) : (
                  <Missing className="w-full aspect-square" pool={pool} />
                )}
              </div>
              <div className="border-t border-border p-3">
                <CaptionBlock
                  label="Alt text"
                  text={image.text}
                  empty="No alt text. None is sent to LinkedIn with this image."
                />
              </div>
            </li>
          ))}
        </ol>
      </div>
    );
  }

  return (
    <section
      className="min-w-0 space-y-4"
      aria-label={`${formatTitle} preview`}
      data-format-preview={`${platform}-${format}`}
    >
      <p className={labelClass}>Preview: {formatTitle}</p>
      {body}
      <PublishReadiness
        formatState={formatState}
        platformLabel={platformLabel}
        formatTitle={formatTitle}
        variant={checks}
      />
    </section>
  );
}
