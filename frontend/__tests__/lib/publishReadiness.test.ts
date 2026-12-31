import { describe, it, expect } from "vitest";
import {
  destinationFormat,
  destinationLabel,
  platformName,
  postSectionId,
  SOCIAL_PLATFORMS,
} from "@/lib/publishReadiness";
import type { CampaignPostFormatState } from "@/lib/types";

function leg(overrides: Partial<CampaignPostFormatState>): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "feed",
    available_formats: ["feed"],
    locked: false,
    ...overrides,
  };
}

// s22: readiness moved to lib/readyLine (backend validation only); this module
// keeps the names the publish bar needs.
describe("labels and links", () => {
  it("names the destination with its format", () => {
    expect(destinationLabel("instagram", leg({ post_format: "reel" }))).toBe("Instagram Reel");
    expect(destinationLabel("linkedin", undefined)).toBe("LinkedIn Post");
    expect(destinationLabel("headless", undefined)).toBe("Blog");
  });

  it("calls a YouTube post a Short, also before its state is known (Story 32-5)", () => {
    expect(destinationLabel("youtube", leg({ platform: "youtube", post_format: "short" }))).toBe("YouTube Short");
    expect(destinationLabel("youtube", undefined)).toBe("YouTube Short");
    expect(SOCIAL_PLATFORMS.has("youtube")).toBe(true);
  });

  it("has no format for a blog destination", () => {
    expect(destinationFormat("headless", undefined)).toBeNull();
    expect(destinationFormat("x", undefined)).toBe("Post");
  });

  it("names platforms by their display name", () => {
    expect(platformName("facebook_page")).toBe("Facebook");
    expect(platformName("unknown")).toBe("unknown");
  });

  it("lists the platforms with a post section", () => {
    expect(SOCIAL_PLATFORMS.has("threads")).toBe(true);
    expect(SOCIAL_PLATFORMS.has("headless")).toBe(false);
  });

  it("links each platform to its post section", () => {
    expect(postSectionId("x")).toBe("post-x");
    expect(postSectionId("facebook_page")).toBe("post-facebook");
  });

  it("labels an unknown format with its raw name, never Post", () => {
    const unknown = leg({ platform: "linkedin", post_format: "newsletter" as CampaignPostFormatState["post_format"] });
    expect(destinationLabel("linkedin", unknown)).toBe("LinkedIn newsletter");
  });
});
