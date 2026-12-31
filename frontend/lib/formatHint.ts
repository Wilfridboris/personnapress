/**
 * Format names and the one-line hint under a destination card's format
 * choice (kit 6.3).
 *
 * Every number comes from the backend `format_limits` on the post-formats
 * state (video_constraints.py durations, platform_limits.py counts), so a
 * limit change updates the copy. Nothing here types a limit.
 */
import type { FormatLimits, PostFormat } from "@/lib/types";

/** The glossary name of each Post Format. */
export const FORMAT_LABELS: Record<PostFormat, string> = {
  feed: "Post",
  poll: "Poll",
  thread: "Thread",
  carousel: "Carousel",
  multi_image: "Multi-image",
  story: "Story",
  document: "Document",
  reel: "Reel",
  video: "Video",
  short: "Short",
};

/** "15 minutes", "90 seconds", "60 seconds": minutes only above 90 seconds and when whole. */
export function durationPhrase(seconds: number): string {
  const whole = Math.round(seconds);
  if (whole > 90 && whole % 60 === 0) {
    const minutes = whole / 60;
    return `${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
  }
  return `${whole} ${whole === 1 ? "second" : "seconds"}`;
}

function maxDuration(limits: FormatLimits | undefined): string | null {
  const seconds = limits?.video_limits?.max_duration_seconds;
  return typeof seconds === "number" && seconds > 0 ? durationPhrase(seconds) : null;
}

/** "2 to 10", or "4" when the range is one number. */
function range(min: number, max: number): string {
  return min === max ? `${max}` : `${min} to ${max}`;
}

/**
 * The hint for `format`, built from that format's entry in `formatLimits`.
 * A missing limit drops its number rather than guessing one.
 */
export function formatHint(format: PostFormat, formatLimits: FormatLimits[] | undefined): string {
  const limits = formatLimits?.find((entry) => entry.post_format === format);
  const media = limits?.media_limits ?? null;
  const duration = maxDuration(limits);

  switch (format) {
    case "feed":
      return "Text with up to one image.";
    case "thread":
      return "A chain of connected posts.";
    case "poll": {
      const poll = limits?.poll;
      return poll
        ? `A question with ${range(poll.min_options, poll.max_options)} choices.`
        : "A question with a few choices.";
    }
    case "carousel": {
      // A carousel that also takes videos (Threads) carries video rules.
      const items = limits?.video_limits ? "images or videos" : "images";
      return media
        ? `${range(media.min_items, media.max_items)} ${items} people swipe through.`
        : `Several ${items} people swipe through.`;
    }
    case "multi_image":
      return media ? `Up to ${media.max_items} images in one post.` : "Several images in one post.";
    case "story":
      return duration
        ? `One image or a video up to ${duration}, shown for 24 hours.`
        : "One image or a video, shown for 24 hours.";
    case "document":
      return media
        ? `Up to ${media.max_items} slides people page through, made into a PDF.`
        : "Slides people page through, made into a PDF.";
    case "reel":
      return duration ? `A vertical video, up to ${duration}.` : "A vertical video.";
    case "video":
      return duration ? `One video in the post, up to ${duration}.` : "One video in the post.";
    case "short":
      return duration ? `A vertical or square video, up to ${duration}.` : "A vertical or square video.";
    default:
      return "";
  }
}
