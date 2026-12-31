/** Story 32-6: YouTube stands after Threads in every list, and its Short has a tall frame. */
import { describe, expect, it } from "vitest";
import { platformOptions } from "@/components/clipping/export/ClipCampaignAction";
import { videoFrameFor } from "@/components/campaigns/VideoPreviewPlayer";
import { accountLink } from "@/lib/accountLink";
import { CALENDAR_PLATFORMS } from "@/lib/calendarEntries";
import { FORMAT_FILTERS, PLATFORM_FILTERS } from "@/lib/contentList";
import { DESTINATION_PLATFORMS, missingPlatforms } from "@/lib/destinationCard";
import type { CampaignPostFormatState } from "@/lib/types";

const names = (list: readonly unknown[]) =>
  list.map((entry) => (typeof entry === "string" ? entry : (entry as { value: string }).value));

describe("where YouTube stands", () => {
  it.each([
    ["the calendar filter", names(CALENDAR_PLATFORMS)],
    ["the content filter", names(PLATFORM_FILTERS)],
    ["the Campaign page", names(DESTINATION_PLATFORMS)],
  ])("straight after Threads in %s", (_where, list) => {
    expect(list[list.indexOf("threads") + 1]).toBe("youtube");
  });

  it("offers Short after Reel in the format filter", () => {
    const formats = names(FORMAT_FILTERS);
    expect(formats[formats.indexOf("reel") + 1]).toBe("short");
  });

  it("is named as not connected only when it can be connected", () => {
    const states = [] as CampaignPostFormatState[];
    expect(missingPlatforms(states)).not.toContain("youtube");
    expect(missingPlatforms(states, true).at(-1)).toBe("youtube");
  });
});

describe("a clip or files that are no Short", () => {
  const option = (platform: string, reason: string) =>
    platformOptions({
      platforms: [],
      skipped: [{ platform, label: platform, reason, text_only: false }],
    } as unknown as Parameters<typeof platformOptions>[0])[0].disabledReason;

  it("says why, and that YouTube takes no text alone", () => {
    expect(option("youtube", "This clip is wider than it is tall. A Short must be vertical or square.")).toBe(
      "This clip is wider than it is tall. A Short must be vertical or square. YouTube cannot post text alone.",
    );
    expect(option("instagram", "Instagram Reel: too long.")).toBe("Cannot post text alone. Instagram Reel: too long.");
  });
});

describe("the video and the channel of a Short", () => {
  it("has a tall frame, also for a square video", () => {
    expect(videoFrameFor("short")).toBe("vertical");
  });

  it("links to the channel by its id, which never changes", () => {
    const channel = { platform: "youtube" as const, connected: true, channel_id: "UC123", channel_title: "Acme Studio" };
    expect(accountLink("youtube", [channel])).toEqual({
      href: "https://www.youtube.com/channel/UC123",
      label: "Open Acme Studio on YouTube",
    });
    expect(accountLink("youtube", [{ ...channel, channel_id: null }])).toBeNull();
  });
});
