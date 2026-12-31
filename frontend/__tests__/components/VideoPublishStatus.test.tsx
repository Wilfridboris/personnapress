import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { VideoPublishStatus, videoPublishStatusText } from "@/components/campaigns/VideoPublishStatus";
import { VIDEO_PUBLISH_POLL_MS, hasVideoPublishInFlight, videoPublishRefetchInterval } from "@/lib/videoPublish";
import type { CampaignPostFormatState, PublishActivity } from "@/lib/types";

function leg(platform: string, activity: PublishActivity | null): CampaignPostFormatState {
  return {
    platform,
    post_format: "story",
    available_formats: ["feed", "story"],
    locked: true,
    publish_activity: activity,
  } as CampaignPostFormatState;
}

describe("VideoPublishStatus (Story 29.3)", () => {
  it("renders a polite monospace status line per leg with activity and nothing otherwise", () => {
    render(
      <VideoPublishStatus
        formatStates={[
          leg("instagram", { phase: "uploading", in_flight: true, percent: 47 }),
          leg("x", { phase: "timed_out", in_flight: false }),
          leg("linkedin", null),
        ]}
      />
    );
    const statuses = screen.getAllByRole("status");
    expect(statuses).toHaveLength(2);
    for (const status of statuses) {
      expect(status).toHaveAttribute("aria-live", "polite");
      expect(status.className).toContain("font-mono");
    }
    expect(screen.getByText("Instagram: sending the video, 40 percent sent.")).toBeInTheDocument();
    expect(screen.getByText(/processing took too long/)).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("value", "47");
    expect(screen.queryByTestId("video-publish-status-linkedin")).toBeNull();
  });

  it("renders nothing when no leg reports activity", () => {
    const { container } = render(<VideoPublishStatus formatStates={[leg("x", null)]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("has plain copy for every phase with no dashes, emoji, or exclamation marks", () => {
    const phases: PublishActivity[] = [
      { phase: "uploading", in_flight: true, percent: null },
      { phase: "processing", in_flight: true, next_check_at: "2026-11-30T10:00:00Z" },
      { phase: "processing", in_flight: true },
      { phase: "published", in_flight: false },
      { phase: "failed", in_flight: false, reason: "Instagram could not process the video." },
      { phase: "failed", in_flight: false },
      { phase: "timed_out", in_flight: false },
    ];
    for (const activity of phases) {
      const text = videoPublishStatusText("facebook_page", activity);
      expect(text.startsWith("Facebook:")).toBe(true);
      expect(text).not.toMatch(/—|--|!/);
      expect(text).not.toMatch(/\p{Extended_Pictographic}/u);
    }
    expect(videoPublishStatusText("x", { phase: "processing", in_flight: true, next_check_at: "2026-11-30T10:00:00Z" }))
      .toMatch(/^X: processing the video\. Next check at /);
  });

  it("shows X's processing percent in 10 point steps (Story 29.8)", () => {
    expect(videoPublishStatusText("x", { phase: "processing", in_flight: true, percent: 47 })).toBe(
      "X: processing the video, 40 percent done.",
    );
    expect(videoPublishStatusText("x", { phase: "uploading", in_flight: true, percent: 33 })).toBe(
      "X: sending the video, 30 percent sent.",
    );
    expect(videoPublishStatusText("x", { phase: "processing", in_flight: true, percent: 140 })).toBe(
      "X: processing the video, 100 percent done.",
    );
    expect(videoPublishStatusText("x", { phase: "processing", in_flight: true, percent: -5 })).toBe(
      "X: processing the video, 0 percent done.",
    );
  });

  it("never asks to publish a YouTube video again, and shows a clock while YouTube still works on it", () => {
    expect(videoPublishStatusText("youtube", { phase: "timed_out", in_flight: false })).toBe(
      "YouTube: still processing the video, so it may take a while to appear.",
    );
    expect(videoPublishStatusText("youtube", { phase: "failed", in_flight: false })).toBe("YouTube: the video was not published.");
    for (const phase of ["timed_out", "failed"] as const) {
      expect(videoPublishStatusText("youtube", { phase, in_flight: false })).not.toMatch(/again|retry/i);
    }
    render(
      <VideoPublishStatus
        formatStates={[
          leg("youtube", { phase: "timed_out", in_flight: false }),
          leg("instagram", { phase: "timed_out", in_flight: false }),
        ]}
      />,
    );
    const icon = (platform: string) => screen.getByTestId(`video-publish-status-${platform}`).querySelector("svg");
    expect(icon("youtube")).toHaveClass("lucide-clock");
    expect(icon("instagram")).not.toHaveClass("lucide-clock");
  });

  it("shows the backend reason once, with no repeated wording", () => {
    expect(videoPublishStatusText("instagram", { phase: "failed", in_flight: false, reason: "Instagram could not process the video, so it was not posted." }))
      .toBe("Instagram: Instagram could not process the video, so it was not posted.");
    expect(videoPublishStatusText("tiktok", { phase: "published", in_flight: false })).toBe("TikTok: video published.");
  });

  it("polls only while a leg is in flight", () => {
    expect(hasVideoPublishInFlight([leg("x", { phase: "processing", in_flight: true })])).toBe(true);
    expect(hasVideoPublishInFlight([leg("x", { phase: "published", in_flight: false })])).toBe(false);
    expect(hasVideoPublishInFlight(undefined)).toBe(false);
    // The hook passes the query data straight to this interval function.
    expect(videoPublishRefetchInterval({ posts: [leg("x", { phase: "uploading", in_flight: true })] })).toBe(VIDEO_PUBLISH_POLL_MS);
    expect(videoPublishRefetchInterval({ posts: [leg("x", { phase: "timed_out", in_flight: false })] })).toBe(false);
    expect(videoPublishRefetchInterval(undefined)).toBe(false);
  });
});
