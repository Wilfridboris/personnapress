import { HeroDemoPoster } from "./HeroDemoPoster";
import { HeroDemoVideo } from "./HeroDemoVideo";

export interface HeroDemoProps {
  /** Poster screenshot shown on its own, or before and instead of the video. */
  posterSrc: string;
  /** Describes the poster for screen readers and search. */
  posterAlt: string;
  /** Intrinsic size of the poster, so the poster-only frame matches it and nothing is cropped. */
  posterWidth: number;
  posterHeight: number;
  /** The demo video. Without it the slot shows the poster only. */
  videoSrc?: string;
}

/**
 * Framed media slot in the hero. With `videoSrc` (the homepage passes the
 * demo film) the frame is 16:9 and plays the muted, looping video, with the
 * poster shown before it loads and on its own under reduced motion. Without
 * `videoSrc` it shows the poster image at its own aspect ratio.
 */
export function HeroDemo({ posterSrc, posterAlt, posterWidth, posterHeight, videoSrc }: HeroDemoProps) {
  return (
    <figure className="border border-ink shadow-brutal bg-paper-deep">
      {videoSrc ? (
        <div className="relative aspect-video overflow-hidden">
          <HeroDemoVideo videoSrc={videoSrc} posterSrc={posterSrc} posterAlt={posterAlt} />
        </div>
      ) : (
        <div className="relative overflow-hidden" style={{ aspectRatio: `${posterWidth} / ${posterHeight}` }}>
          <HeroDemoPoster posterSrc={posterSrc} posterAlt={posterAlt} preload />
        </div>
      )}
    </figure>
  );
}
