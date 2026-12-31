"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { ExternalLink, VideoOff } from "lucide-react";
import { videoFacts } from "@/components/campaigns/videoFit";
import { videoFailure } from "@/lib/videoAssets";
import { cn } from "@/lib/utils";
import type { PostFormat, VideoAsset } from "@/lib/types";

/**
 * How the player is framed (Story 29.11):
 * `vertical` is a 9:16 frame (Reels, video Stories and Shorts), with bars around a square video;
 * `natural` follows the video's own shape, kept between 9:16 and 16:9, the
 * way feed posts on X, LinkedIn and Threads show it.
 */
export type VideoFrame = "vertical" | "natural";

/** Tallest and widest shapes a `natural` frame keeps (width divided by height). */
const NATURAL_MIN_RATIO = 9 / 16;
const NATURAL_MAX_RATIO = 16 / 9;
/** Width of the 9:16 `vertical` frame, in rem (Tailwind `max-w-[15rem]`). */
const VERTICAL_MAX_WIDTH_REM = 15;
/** Height cap of a `natural` frame, in rem: the same height as the vertical frame. */
const NATURAL_MAX_HEIGHT_REM = (VERTICAL_MAX_WIDTH_REM * 16) / 9;

interface VideoPreviewPlayerProps {
  video: VideoAsset;
  /** Accessible name naming the leg, e.g. "Instagram Reel video: launch.mp4". */
  label: string;
  frame: VideoFrame;
  /** The cover image, shown until the video plays (Story 36-8). */
  poster?: string | null;
  className?: string;
}

/** The displayed shape of a video from its verified metadata, clamped for a `natural` frame. */
export function naturalRatio(video: VideoAsset | null): number {
  const width = video?.metadata?.width ?? 0;
  const height = video?.metadata?.height ?? 0;
  if (!width || !height || !Number.isFinite(width / height)) return 16 / 9;
  return Math.min(NATURAL_MAX_RATIO, Math.max(NATURAL_MIN_RATIO, width / height));
}

/** How a format frames its video: Reels, Stories and Shorts are 9:16; feed videos keep their own shape. */
export function videoFrameFor(format: PostFormat): VideoFrame {
  return format === "reel" || format === "story" || format === "short" ? "vertical" : "natural";
}

/** The box of a video's cover in the post's shape, at most `maxHeightRem` tall. */
export function coverFrame(video: VideoAsset | null, format: PostFormat, maxHeightRem: number) {
  const ratio = videoFrameFor(format) === "vertical" ? 9 / 16 : naturalRatio(video);
  const style: CSSProperties = { aspectRatio: String(ratio), maxWidth: `${(maxHeightRem * ratio).toFixed(2)}rem` };
  return { ratio, style };
}

/** True when the element takes no space on the page (display: none on it or an ancestor). */
function isHidden(el: HTMLElement): boolean {
  return el.getClientRects().length === 0;
}

/**
 * A playable preview of one stored Campaign video (Story 29.11).
 *
 * A native `<video>` with the browser's own controls (keyboard operable),
 * `playsInline`, `preload="metadata"`, never autoplay and never loop; its
 * `src` is the stored public URL from the API (no proxy); a deleted video has
 * none and shows as `RemovedVideoPreview` instead. It pauses itself
 * whenever it stops taking space on the page, so a pane the Epic 22 mobile
 * tab strip hides with CSS (it stays mounted) can never be heard, and a
 * `play` while hidden is undone at once. A video the browser cannot play
 * (an unsupported type, or a codec such as HEVC without a decoder, read as
 * no picture size) shows a plain message and a link to open the file. The
 * duration and size come from the verified metadata. Nothing is animated, so
 * `prefers-reduced-motion` has nothing to reduce.
 */
export function VideoPreviewPlayer({ video, label, frame, poster, className }: VideoPreviewPlayerProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  // Callers key the player on the video, so a new file starts with a fresh state.
  const [failure, setFailure] = useState<"unplayable" | "unreachable" | null>(null);
  const facts = videoFacts(video);
  // A cover fills the frame, as the platforms show it; the video itself is never cut.
  const [started, setStarted] = useState(false);
  const showsPoster = !!poster && !started;

  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    const pauseIfHidden = () => {
      if (!el.paused && isHidden(el)) el.pause();
    };
    el.addEventListener("play", pauseIfHidden);
    // Without ResizeObserver, playback itself checks a few times a second.
    el.addEventListener("timeupdate", pauseIfHidden);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      // A pane hidden with display: none shrinks to nothing: pause it.
      observer = new ResizeObserver(pauseIfHidden);
      observer.observe(el);
    }
    return () => {
      el.removeEventListener("play", pauseIfHidden);
      el.removeEventListener("timeupdate", pauseIfHidden);
      observer?.disconnect();
    };
  }, [failure]);

  function handleError() {
    if (!video.url) return;
    void videoFailure(video.url, videoRef.current?.error?.code).then(setFailure);
  }

  function handleLoadedMetadata() {
    const el = videoRef.current;
    // Sound but no picture: the browser has no decoder for this video track.
    if (el && el.videoWidth === 0 && (video.metadata?.width ?? 0) > 0) {
      el.pause();
      setFailure("unplayable");
    }
  }

  const ratio = frame === "vertical" ? 9 / 16 : naturalRatio(video);
  const frameStyle: CSSProperties =
    frame === "vertical"
      ? {}
      : {
          aspectRatio: String(ratio),
          // A tall video narrows so the frame stays within the height cap.
          maxWidth: ratio < 1 ? `${(NATURAL_MAX_HEIGHT_REM * ratio).toFixed(2)}rem` : undefined,
        };

  return (
    <figure className={cn("min-w-0 space-y-2", className)} data-video-preview={video.id}>
      <div
        className={cn(
          "mx-auto w-full overflow-hidden border border-ink bg-ink shadow-[4px_4px_0px_#111111]",
          frame === "vertical" && "aspect-[9/16] max-w-[15rem]", // VERTICAL_MAX_WIDTH_REM
        )}
        style={frameStyle}
        data-preview-frame={frame}
      >
        {failure ? (
          <div
            className="flex size-full flex-col items-center justify-center gap-3 bg-paper p-4 text-center"
            data-video-unplayable=""
          >
            <VideoOff className="size-6 text-ink" aria-hidden="true" />
            <p className="text-sm text-ink text-pretty">
              {failure === "unreachable"
                ? "The video could not load here. Check your connection, then reload the page."
                : "This browser cannot play this video here. It can still be published."}
            </p>
            <a
              href={video.url ?? undefined}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-11 items-center gap-1.5 border border-ink bg-white px-4 text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
            >
              Open the video file
              <ExternalLink className="size-4" aria-hidden="true" />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          </div>
        ) : (
          <video
            ref={videoRef}
            src={video.url ?? undefined}
            controls
            playsInline
            preload="metadata"
            poster={poster ?? undefined}
            aria-label={label}
            onError={handleError}
            onLoadedMetadata={handleLoadedMetadata}
            onPlay={() => setStarted(true)}
            onSeeking={() => setStarted(true)}
            className={cn("block size-full", showsPoster ? "object-cover" : "object-contain")}
          />
        )}
      </div>
      {facts ? (
        <figcaption className="text-center text-xs font-mono text-graphite" data-video-facts="">
          {facts}
        </figcaption>
      ) : null}
    </figure>
  );
}
