import { describe, it, expect } from "vitest";
import {
  destinationLabel,
  needsSentence,
  platformReadiness,
  postSectionId,
  NOT_READY_FALLBACK,
  OVER_LIMIT_REASON,
  type ReadinessCampaign,
} from "@/lib/publishReadiness";
import type { CampaignPostFormatState } from "@/lib/types";

function campaign(overrides: Partial<ReadinessCampaign> = {}): ReadinessCampaign {
  return {
    x_post: null,
    linkedin_post: null,
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    image_url: null,
    ...overrides,
  };
}

function leg(overrides: Partial<CampaignPostFormatState>): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "feed",
    available_formats: ["feed"],
    locked: false,
    ...overrides,
  };
}

describe("platformReadiness: non-Post legs use the leg verdict", () => {
  it("an Instagram Reel with its video is ready without a featured image", () => {
    const reel = leg({ post_format: "reel", publish_ready: true, validation: { valid: true, messages: [] } });
    expect(platformReadiness("instagram", reel, campaign())).toEqual({ ready: true, reason: null });
  });

  it("an Instagram Reel without a video gives the first validation message", () => {
    const reel = leg({
      post_format: "reel",
      validation: { valid: false, messages: ["Choose a video for this Reel.", "Second."] },
    });
    expect(platformReadiness("instagram", reel, campaign())).toEqual({
      ready: false,
      reason: "Choose a video for this Reel.",
    });
  });

  it("a leg with no publisher yet is not ready, with the fallback reason", () => {
    const story = leg({ post_format: "story", publish_ready: false, validation: { valid: true, messages: [] } });
    expect(platformReadiness("instagram", story, campaign({ image_url: "i.png" }))).toEqual({
      ready: false,
      reason: NOT_READY_FALLBACK,
    });
  });

  it("an invalid leg with no messages uses the fallback reason", () => {
    const poll = leg({ platform: "x", post_format: "poll", validation: { valid: false, messages: [] } });
    expect(platformReadiness("x", poll, campaign()).reason).toBe(NOT_READY_FALLBACK);
  });

  it("a non-Post leg with no verdict yet is ready (the backend has nothing to refuse)", () => {
    const video = leg({ platform: "linkedin", post_format: "video" });
    expect(platformReadiness("linkedin", video, campaign()).ready).toBe(true);
  });

  it("an X Thread does not need x_post", () => {
    const thread = leg({ platform: "x", post_format: "thread", validation: { valid: true, messages: [] } });
    expect(platformReadiness("x", thread, campaign()).ready).toBe(true);
  });
});

describe("platformReadiness: Post format fallback per platform", () => {
  const feedLeg = (platform: string) => leg({ platform, post_format: "feed" });

  it.each([undefined, null, "feed"] as const)("uses the fallback for leg %s", (kind) => {
    const l = kind === "feed" ? feedLeg("x") : kind;
    expect(platformReadiness("x", l, campaign())).toEqual({ ready: false, reason: "Needs post text" });
  });

  it("X needs x_post", () => {
    expect(platformReadiness("x", undefined, campaign({ x_post: "" })).reason).toBe("Needs post text");
    expect(platformReadiness("x", undefined, campaign({ x_post: "Hello" })).ready).toBe(true);
  });

  it("LinkedIn needs linkedin_post", () => {
    expect(platformReadiness("linkedin", feedLeg("linkedin"), campaign()).reason).toBe("Needs post text");
    expect(platformReadiness("linkedin", feedLeg("linkedin"), campaign({ linkedin_post: "Hi" })).ready).toBe(true);
  });

  it("an Instagram post with no image needs a featured image", () => {
    expect(platformReadiness("instagram", feedLeg("instagram"), campaign({ instagram_caption: "Cap" }))).toEqual({
      ready: false,
      reason: "Needs a featured image",
    });
  });

  it("an Instagram post with an image needs post text or LinkedIn text", () => {
    expect(platformReadiness("instagram", undefined, campaign({ image_url: "i.png" })).reason).toBe("Needs post text");
    expect(platformReadiness("instagram", undefined, campaign({ image_url: "i.png", linkedin_post: "Li" })).ready).toBe(true);
    expect(platformReadiness("instagram", undefined, campaign({ image_url: "i.png", instagram_caption: "Ig" })).ready).toBe(true);
  });

  it("Instagram mirrors the backend when the post text is only whitespace", () => {
    // `instagram_caption or linkedin_post` picks the whitespace caption, which strips to empty.
    expect(
      platformReadiness("instagram", undefined, campaign({ image_url: "i.png", instagram_caption: "  ", linkedin_post: "Li" })).ready,
    ).toBe(false);
  });

  it("Facebook needs facebook_post or linkedin_post", () => {
    expect(platformReadiness("facebook_page", undefined, campaign()).reason).toBe("Needs post text");
    expect(platformReadiness("facebook_page", undefined, campaign({ linkedin_post: "Li" })).ready).toBe(true);
    expect(platformReadiness("facebook_page", undefined, campaign({ facebook_post: "Fb" })).ready).toBe(true);
  });

  it("Threads needs threads_post or x_post", () => {
    expect(platformReadiness("threads", undefined, campaign()).reason).toBe("Needs post text");
    expect(platformReadiness("threads", undefined, campaign({ x_post: "X" })).ready).toBe(true);
    expect(platformReadiness("threads", undefined, campaign({ threads_post: "Th" })).ready).toBe(true);
  });

  it.each(["headless", "wordpress", "webflow"])("%s is always ready", (platform) => {
    expect(platformReadiness(platform, undefined, campaign())).toEqual({ ready: true, reason: null });
  });
});

describe("labels and links", () => {
  it("names the destination with its format", () => {
    expect(destinationLabel("instagram", leg({ post_format: "reel" }))).toBe("Instagram Reel");
    expect(destinationLabel("linkedin", undefined)).toBe("LinkedIn Post");
    expect(destinationLabel("headless", undefined)).toBe("Blog");
  });

  it("links each platform to its post section", () => {
    expect(postSectionId("x")).toBe("post-x");
    expect(postSectionId("facebook_page")).toBe("post-facebook");
  });

  it("writes the needs line in sentence case", () => {
    expect(needsSentence("x", "Needs post text")).toBe("X needs post text.");
    expect(needsSentence("instagram", "Choose a video for this Reel.")).toBe("Instagram: Choose a video for this Reel.");
  });
});

describe("review fixes", () => {
  it.each([
    ["x", { x_post: "a".repeat(281) }],
    ["linkedin", { linkedin_post: "a".repeat(3001) }],
    ["instagram", { image_url: "https://img/a.png", instagram_caption: "a".repeat(2201) }],
    ["threads", { threads_post: "a".repeat(501) }],
    ["facebook_page", { facebook_post: "a".repeat(63207) }],
  ] as const)("treats %s Feed text over the limit as not ready", (platform, fields) => {
    expect(platformReadiness(platform, null, campaign(fields))).toEqual({
      ready: false,
      reason: OVER_LIMIT_REASON,
    });
  });

  it("keeps Post format text at the limit ready", () => {
    expect(platformReadiness("x", null, campaign({ x_post: "a".repeat(280) })).ready).toBe(true);
  });

  it("falls back when a leg's first message is empty", () => {
    const reel = leg({ platform: "instagram", post_format: "reel", validation: { valid: false, messages: [""] } });
    expect(platformReadiness("instagram", reel, campaign()).reason).toBe(NOT_READY_FALLBACK);
  });

  it("labels an unknown format with its raw name, never Post", () => {
    const unknown = leg({ platform: "linkedin", post_format: "newsletter" as CampaignPostFormatState["post_format"] });
    expect(destinationLabel("linkedin", unknown)).toBe("LinkedIn newsletter");
  });

  it("uses the given label in the needs line", () => {
    expect(needsSentence("instagram", "Needs a featured image", "@brand")).toBe("@brand needs a featured image.");
  });
});
