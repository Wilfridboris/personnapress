import { describe, it, expect } from "vitest";
import { durationPhrase, formatHint } from "@/lib/formatHint";
import type { FormatLimits, MediaLimits, VideoLimits } from "@/lib/types";

// Values as the backend sends them (video_constraints.py and platform_limits.py,
// kit 6.3 table as of 2026-12-03). The hint only reads them.
function media(min_items: number, max_items: number): MediaLimits {
  return { min_items, max_items };
}

function video(max_duration_seconds: number): VideoLimits {
  return {
    label: "",
    containers: [],
    container_summary: "",
    video_codecs: [],
    audio_codecs: [],
    min_duration_seconds: null,
    max_duration_seconds,
    min_bytes: null,
    max_bytes: null,
    min_aspect_ratio: null,
    max_aspect_ratio: null,
    recommended_aspect_ratio: null,
    min_width: null,
    max_width: null,
    min_height: null,
    max_height: null,
    min_frame_rate: null,
    max_frame_rate: null,
    complete: true,
    summary: [],
  };
}

const instagram: FormatLimits[] = [
  { post_format: "feed" },
  { post_format: "carousel", media_limits: media(2, 10) },
  { post_format: "story", media_limits: media(1, 1), video_limits: video(60) },
  { post_format: "reel", video_limits: video(900) },
];
const facebook: FormatLimits[] = [
  { post_format: "feed" },
  { post_format: "story", media_limits: media(1, 1), video_limits: video(60) },
  { post_format: "reel", video_limits: video(90) },
];
const threads: FormatLimits[] = [
  { post_format: "feed" },
  { post_format: "carousel", media_limits: media(2, 20), video_limits: video(300) },
  { post_format: "video", video_limits: video(300) },
];
const x: FormatLimits[] = [
  { post_format: "feed" },
  { post_format: "poll", poll: { min_options: 2, max_options: 4, max_question_chars: 280, max_option_chars: 25, default_duration_minutes: 1440 } },
  { post_format: "thread" },
  { post_format: "multi_image", media_limits: media(1, 4) },
  { post_format: "video", video_limits: video(1200) },
];
const linkedin: FormatLimits[] = [
  { post_format: "feed" },
  { post_format: "multi_image", media_limits: media(2, 20) },
  { post_format: "poll", poll: { min_options: 2, max_options: 4, max_question_chars: 140, max_option_chars: 30, default_duration_minutes: 1440 } },
  { post_format: "document", media_limits: media(1, 10) },
  { post_format: "video", video_limits: video(1800) },
];

describe("durationPhrase", () => {
  it("reads whole minutes above 90 seconds and seconds otherwise", () => {
    expect(durationPhrase(900)).toBe("15 minutes");
    expect(durationPhrase(90)).toBe("90 seconds");
    expect(durationPhrase(60)).toBe("60 seconds");
    expect(durationPhrase(1200)).toBe("20 minutes");
    expect(durationPhrase(150)).toBe("150 seconds");
  });
});

describe("formatHint (kit 6.3 table)", () => {
  it("words the Post, Thread and Poll hints", () => {
    expect(formatHint("feed", x)).toBe("Text with up to one image.");
    expect(formatHint("thread", x)).toBe("A chain of connected posts.");
    expect(formatHint("poll", x)).toBe("A question with 2 to 4 choices.");
    expect(formatHint("poll", linkedin)).toBe("A question with 2 to 4 choices.");
  });

  it("words the Carousel hints, with videos for Threads", () => {
    expect(formatHint("carousel", instagram)).toBe("2 to 10 images people swipe through.");
    expect(formatHint("carousel", threads)).toBe("2 to 20 images or videos people swipe through.");
  });

  it("words the Multi-image hints from the maximum", () => {
    expect(formatHint("multi_image", x)).toBe("Up to 4 images in one post.");
    expect(formatHint("multi_image", linkedin)).toBe("Up to 20 images in one post.");
  });

  it("words the Story, Document, Reel and Video hints", () => {
    expect(formatHint("story", instagram)).toBe("One image or a video up to 60 seconds, shown for 24 hours.");
    expect(formatHint("story", facebook)).toBe("One image or a video up to 60 seconds, shown for 24 hours.");
    expect(formatHint("document", linkedin)).toBe("Up to 10 slides people page through, made into a PDF.");
    expect(formatHint("reel", instagram)).toBe("A vertical video, up to 15 minutes.");
    expect(formatHint("reel", facebook)).toBe("A vertical video, up to 90 seconds.");
    expect(formatHint("video", x)).toBe("One video in the post, up to 20 minutes.");
    expect(formatHint("video", linkedin)).toBe("One video in the post, up to 30 minutes.");
    expect(formatHint("video", threads)).toBe("One video in the post, up to 5 minutes.");
  });

  it("words the Short hint (Story 32-5)", () => {
    expect(formatHint("short", [{ post_format: "short", video_limits: video(180) }])).toBe(
      "A vertical or square video, up to 3 minutes.",
    );
  });

  it("follows a changed backend limit instead of a typed one", () => {
    expect(formatHint("reel", [{ post_format: "reel", video_limits: video(180) }])).toBe(
      "A vertical video, up to 3 minutes.",
    );
  });

  it("drops the number when the limit is missing", () => {
    expect(formatHint("reel", undefined)).toBe("A vertical video.");
    expect(formatHint("short", undefined)).toBe("A vertical or square video.");
    expect(formatHint("carousel", [])).toBe("Several images people swipe through.");
    expect(formatHint("poll", [])).toBe("A question with a few choices.");
  });
});
