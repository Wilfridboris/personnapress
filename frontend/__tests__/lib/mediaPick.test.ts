import { describe, it, expect } from "vitest";
import {
  acceptedKinds,
  isSingleItem,
  moveItem,
  pickInstruction,
  pickItems,
  pickReason,
  publishesAltText,
  toggleChoice,
  usesMedia,
} from "@/lib/mediaPick";
import type { MediaLimits, VideoAsset } from "@/lib/types";

const carouselLimits: MediaLimits = { min_items: 2, max_items: 10 };
const storyLimits: MediaLimits = { min_items: 1, max_items: 1 };

function video(extra: Partial<VideoAsset> = {}): VideoAsset {
  return {
    id: "v1",
    status: "ready",
    url: "https://example.test/v1.mp4",
    filename: "clip.mp4",
    created_at: "2026-12-01T00:00:00Z",
    expires_at: null,
    metadata: null,
    fits: [],
    ...extra,
  };
}

describe("acceptedKinds", () => {
  it("takes a video only for a Reel or a Video post", () => {
    expect(acceptedKinds("instagram", "reel")).toEqual(["video"]);
    expect(acceptedKinds("x", "video")).toEqual(["video"]);
  });
  it("takes images or a video for a Story, and both for the Threads Carousel", () => {
    expect(acceptedKinds("instagram", "story")).toEqual(["image", "video"]);
    expect(acceptedKinds("threads", "carousel")).toEqual(["image", "video"]);
  });
  it("takes images only for other carousels and multi-image posts", () => {
    expect(acceptedKinds("instagram", "carousel")).toEqual(["image"]);
    expect(acceptedKinds("linkedin", "multi_image")).toEqual(["image"]);
  });
});

describe("pickReason", () => {
  const carousel = { platform: "instagram", format: "carousel" as const, limits: carouselLimits, selectedCount: 3 };

  it("refuses the wrong kind with the format's name", () => {
    expect(pickReason({ ...carousel }, { kind: "video", video: video(), selected: false })).toBe(
      "A Carousel takes images.",
    );
    expect(
      pickReason({ platform: "instagram", format: "reel", limits: null, selectedCount: 0 }, { kind: "image", selected: false }),
    ).toBe("A Reel needs a video.");
    expect(
      pickReason({ platform: "linkedin", format: "video", limits: null, selectedCount: 0 }, { kind: "image", selected: false }),
    ).toBe("A Video post needs a video.");
  });

  it("refuses an image once the format is full, from the backend limit", () => {
    expect(pickReason({ ...carousel, selectedCount: 10 }, { kind: "image", selected: false })).toBe(
      "A Carousel holds up to 10 images.",
    );
    expect(pickReason({ ...carousel, selectedCount: 9 }, { kind: "image", selected: false })).toBeNull();
  });

  it("names images or videos for a full Threads Carousel", () => {
    const threads = { platform: "threads", format: "carousel" as const, limits: { min_items: 2, max_items: 20 }, selectedCount: 20 };
    expect(pickReason(threads, { kind: "image", selected: false })).toBe("A Carousel holds up to 20 images or videos.");
  });

  it("shows the backend's own fit message for a video that does not fit", () => {
    const message = "This video is 2 min 10 s long. Facebook Reels can be at most 1 min 30 s long.";
    const tooLong = video({
      fits: [{ platform: "facebook_page", post_format: "reel", label: "Facebook Reel", fits: false, messages: [message], blocker: null }],
    });
    expect(
      pickReason({ platform: "facebook_page", format: "reel", limits: null, selectedCount: 0 }, { kind: "video", video: tooLong, selected: false }),
    ).toBe(message);
  });

  it("keeps the format name's glossary case in a fit sentence", () => {
    const misfit = video({
      fits: [{ platform: "instagram", post_format: "reel", label: "Instagram Reel", fits: false, messages: [], blocker: null }],
    });
    expect(
      pickReason({ platform: "instagram", format: "reel", limits: null, selectedCount: 0 }, { kind: "video", video: misfit, selected: false }),
    ).toBe("This video does not fit a Reel.");
  });

  it("shows a blocker, and refuses a video still processing", () => {
    const blocked = video({
      fits: [{ platform: "x", post_format: "video", label: "X Video", fits: false, messages: [], blocker: "X video is not available yet." }],
    });
    const ctx = { platform: "x", format: "video" as const, limits: null, selectedCount: 0 };
    expect(pickReason(ctx, { kind: "video", video: blocked, selected: false })).toBe("X video is not available yet.");
    expect(pickReason(ctx, { kind: "video", video: video({ status: "pending" }), selected: false })).toBe(
      "This video is still processing.",
    );
  });

  it("refuses a deleted video with the way out, and lists it last (Story 36-9)", () => {
    const gone = video({ id: "gone", status: "removed", url: null });
    const ctx = { platform: "instagram", format: "reel" as const, limits: null, selectedCount: 0 };
    expect(pickReason(ctx, { kind: "video", video: gone, selected: false })).toBe(
      "This video was deleted after it was posted. Upload it again to use it here.",
    );
    const items = pickItems([{ id: "a", url: "u", alt: null }], [gone, video({ id: "v1" })], () => false);
    expect(items.map((item) => item.id)).toEqual(["a", "v1", "gone"]);
  });

  it("never refuses an item already in the post, and never calls a single-item format full", () => {
    expect(pickReason({ ...carousel, selectedCount: 10 }, { kind: "video", video: video(), selected: true })).toBeNull();
    expect(
      pickReason({ platform: "instagram", format: "story", limits: storyLimits, selectedCount: 1 }, { kind: "image", selected: false }),
    ).toBeNull();
  });
});

describe("choice helpers", () => {
  it("toggles in order, and swaps for a single-item format", () => {
    expect(toggleChoice(["a", "b"], "c", false)).toEqual(["a", "b", "c"]);
    expect(toggleChoice(["a", "b"], "a", false)).toEqual(["b"]);
    expect(toggleChoice(["a"], "b", true)).toEqual(["b"]);
  });

  it("moves an item one place and leaves the ends alone", () => {
    expect(moveItem(["1", "2", "3"], 0, 1)).toEqual(["2", "1", "3"]);
    expect(moveItem(["1", "2", "3"], 2, -1)).toEqual(["1", "3", "2"]);
    expect(moveItem(["1", "2", "3"], 0, -1)).toEqual(["1", "2", "3"]);
    expect(moveItem(["1", "2", "3"], 2, 1)).toEqual(["1", "2", "3"]);
  });

  it("knows single-item formats, media formats and alt text formats", () => {
    expect(isSingleItem("reel", null)).toBe(true);
    expect(isSingleItem("story", storyLimits)).toBe(true);
    // A Story is single-item even when its limits are unknown.
    expect(isSingleItem("story", null)).toBe(true);
    expect(isSingleItem("carousel", carouselLimits)).toBe(false);
    expect(usesMedia("carousel")).toBe(true);
    expect(usesMedia("short")).toBe(true);
    expect(usesMedia("feed")).toBe(false);
    expect(usesMedia("document")).toBe(false);
    expect(publishesAltText("instagram", "carousel")).toBe(true);
    expect(publishesAltText("x", "multi_image")).toBe(false);
  });

  it("writes the picker instruction from the limits", () => {
    expect(pickInstruction("instagram", "carousel", carouselLimits)).toBe("Choose 2 to 10 images, in the order they show.");
    expect(pickInstruction("x", "multi_image", { min_items: 1, max_items: 4 })).toBe("Choose up to 4 images, in the order they show.");
    expect(pickInstruction("instagram", "reel", null)).toBe("Choose one video.");
    expect(pickInstruction("instagram", "story", storyLimits)).toBe("Choose one image or one video.");
  });

  it("lists images then videos, names them, and leaves out expired uploads", () => {
    const items = pickItems(
      [{ id: "i1", url: "u1", alt: "Team photo" }, { id: "i2", url: "u2", alt: null }],
      [video({ id: "v1", filename: null }), video({ id: "v2", status: "pending" })],
      (v) => v.id === "v2",
    );
    expect(items.map((i) => [i.id, i.kind, i.name])).toEqual([
      ["i1", "image", "Team photo"],
      ["i2", "image", "Image 2"],
      ["v1", "video", "Video 1"],
    ]);
  });
});
