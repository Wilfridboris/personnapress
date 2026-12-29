import { describe, it, expect } from "vitest";
import {
  accountLine,
  formatLockReason,
  joinWithOr,
  missingPlatforms,
  platformForSection,
  sectionKeyFor,
} from "@/lib/destinationCard";
import type { CampaignPostFormatState, PlatformConnectionStatus } from "@/lib/types";

function state(platform: string): CampaignPostFormatState {
  return { platform, post_format: "feed", available_formats: ["feed"], locked: false };
}

describe("destination card rules (s20)", () => {
  it("maps Facebook to its section key and back", () => {
    expect(sectionKeyFor("facebook_page")).toBe("facebook");
    expect(platformForSection("facebook")).toBe("facebook_page");
    expect(sectionKeyFor("x")).toBe("x");
  });

  it("reads the account handle, or the LinkedIn page name for an organization", () => {
    const ig: PlatformConnectionStatus = { platform: "instagram", connected: true, account_identifier: "acme.studio" };
    expect(accountLine(ig)).toBe("acme.studio");
    const page: PlatformConnectionStatus = {
      platform: "linkedin",
      connected: true,
      account_identifier: "Boris",
      linkedin_target: "organization",
      linkedin_org_name: "FastiAds",
    };
    expect(accountLine(page)).toBe("FastiAds page");
    expect(accountLine({ ...page, linkedin_target: "personal" })).toBe("Boris");
    expect(accountLine(undefined)).toBeNull();
    expect(accountLine({ platform: "x", connected: false, account_identifier: "gone" })).toBeNull();
  });

  it("names the platforms with no card, in card order, joined with or", () => {
    const missing = missingPlatforms([state("x"), state("linkedin"), state("instagram")]);
    expect(missing).toEqual(["facebook_page", "threads"]);
    expect(joinWithOr(["Facebook", "Threads"])).toBe("Facebook or Threads");
    expect(joinWithOr(["Instagram", "Facebook", "Threads"])).toBe("Instagram, Facebook or Threads");
    expect(joinWithOr(["Threads"])).toBe("Threads");
  });

  it("gives the format lock reason, published first", () => {
    expect(formatLockReason({ published: false, publishing: false, videoProcessing: true })).toBe(
      "Format is locked while the video is processing.",
    );
    expect(formatLockReason({ published: false, publishing: true, videoProcessing: true })).toBe(
      "Format is locked while the post is publishing.",
    );
    expect(formatLockReason({ published: true, publishing: true, videoProcessing: false })).toBe(
      "Format cannot change after publishing.",
    );
    expect(formatLockReason({ published: false, publishing: false, videoProcessing: true, resultUnknown: true })).toBe(
      "This post may already be live. Its format can change once you have answered above.",
    );
    expect(formatLockReason({ published: false, publishing: false, videoProcessing: false })).toBeUndefined();
  });
});
