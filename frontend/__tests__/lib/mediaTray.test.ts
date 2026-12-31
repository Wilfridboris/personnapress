import { describe, it, expect } from "vitest";
import {
  buildTrayItems,
  expiryLine,
  formatUsesMedia,
  heldByPublishedPost,
  legsToSwap,
  itemName,
  joinNames,
  legName,
  openUses,
  swappedSelection,
  usedInLine,
  usesOf,
  type LocalUpload,
} from "@/lib/mediaTray";
import {
  expiresInDays,
  formatBytes,
  formatClock,
  formatLength,
  isExpired,
  lengthWarning,
  uploadProblem,
} from "@/lib/videoAssets";
import type { CampaignPostFormatState, MediaItem, VideoAsset, VideoUploadLimits } from "@/lib/types";

const NOW = Date.parse("2026-12-10T12:00:00Z");
const DAY = 24 * 60 * 60 * 1000;

function image(id: string, alt: string | null = null): MediaItem {
  return { id, url: `https://cdn/${id}.png`, alt, media_type: "image", position: 0, created_at: "2026-12-01T00:00:00" };
}

function video(id: string, overrides: Partial<VideoAsset> = {}): VideoAsset {
  return {
    id,
    status: "ready",
    url: `https://cdn/${id}.mp4`,
    filename: `${id}.mp4`,
    created_at: "2026-12-01T00:00:00",
    expires_at: null,
    metadata: {
      duration_seconds: 24, width: 1080, height: 1920, rotation: 0, container: "mp4",
      video_codec: "h264", audio_codec: "aac", frame_rate: 30, byte_size: 1, has_audio: true,
    },
    fits: [],
    ...overrides,
  };
}

function leg(platform: string, post_format: CampaignPostFormatState["post_format"], refs: string[] = [], status = "pending"): CampaignPostFormatState {
  return { platform, post_format, available_formats: [post_format], locked: false, media_refs: refs, status };
}

const limits: VideoUploadLimits = {
  max_bytes: 1_000_000_000, containers: ["mov", "mp4"], container_summary: "MP4 or MOV",
  mime_types: ["video/mp4", "video/quicktime"], extensions: [".mov", ".mp4"], max_items: 5,
};

describe("buildTrayItems", () => {
  it("puts the featured image first, then images, videos and uploads", () => {
    const upload: LocalUpload = {
      key: "upload-1", kind: "image", file: new File(["x"], "new.png"), state: "uploading",
      progress: null, error: null, replaces: null, serverId: null,
    };
    const items = buildTrayItems({
      images: [image("a"), image("b", "Spring banner")],
      videos: [video("v1")],
      featuredUrl: "https://cdn/b.png",
      featuredAlt: "ignored for a pool item",
      uploads: [upload],
      now: NOW,
    });
    expect(items.map((i) => i.key)).toEqual(["image-b", "image-a", "video-v1", "upload-1"]);
    expect(items[0]).toMatchObject({ featured: true, id: "b", alt: "Spring banner" });
    expect(items[2]).toMatchObject({ kind: "video", durationSeconds: 24, state: "ready" });
    expect(items[3]).toMatchObject({ state: "uploading", filename: "new.png" });
  });

  it("still shows a featured image that has no pool item", () => {
    const items = buildTrayItems({ images: [], videos: [], featuredUrl: "https://cdn/x.png", featuredAlt: "Old", uploads: [], now: NOW });
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ key: "featured", id: null, featured: true, alt: "Old" });
  });

  it("leaves documents out and shows a video being uploaded once", () => {
    const doc = { ...image("d"), media_type: "document" };
    const upload: LocalUpload = {
      key: "upload-2", kind: "video", file: new File(["x"], "v2.mp4"), state: "uploading",
      progress: 10, error: null, replaces: null, serverId: "v2",
    };
    const items = buildTrayItems({
      images: [doc], videos: [video("v2", { status: "pending", expires_at: new Date(NOW + DAY).toISOString() })],
      featuredUrl: null, featuredAlt: null, uploads: [upload], now: NOW,
    });
    expect(items.map((i) => i.key)).toEqual(["upload-2"]);
  });

  it("keeps a finished upload until the server lists it, then shows only the server item", () => {
    const upload: LocalUpload = {
      key: "u1", kind: "video", file: new File(["x"], "clip.mp4"), state: "processing", progress: null,
      error: null, replaces: null, serverId: "v9", doneId: "v9",
    };
    // Listed but still pending: the upload's own processing tile stays, never "Upload failed."
    let items = buildTrayItems({
      images: [], videos: [video("v9", { status: "pending", expires_at: new Date(NOW + 5 * DAY).toISOString() })],
      featuredUrl: null, featuredAlt: null, uploads: [upload], now: NOW,
    });
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ key: "u1", state: "processing", error: null });
    items = buildTrayItems({ images: [], videos: [video("v9")], featuredUrl: null, featuredAlt: null, uploads: [upload], now: NOW });
    expect(items.map((i) => i.key)).toEqual(["video-v9"]);
    const img: LocalUpload = { ...upload, key: "u2", kind: "image", serverId: null, doneId: "n1", doneUrl: "https://cdn/n1.png" };
    expect(buildTrayItems({ images: [], videos: [], featuredUrl: null, featuredAlt: null, uploads: [img], now: NOW })).toHaveLength(1);
    expect(buildTrayItems({ images: [image("n1")], videos: [], featuredUrl: null, featuredAlt: null, uploads: [img], now: NOW }).map((i) => i.key)).toEqual(["image-n1"]);
  });

  it("marks a pending upload failed with its expiry, and an expired one Expired", () => {
    const items = buildTrayItems({
      images: [],
      videos: [
        video("soon", { status: "pending", expires_at: new Date(NOW + 2 * DAY + 1000).toISOString() }),
        video("old", { status: "pending", expires_at: new Date(NOW - 1000).toISOString() }),
      ],
      featuredUrl: null, featuredAlt: null, uploads: [], now: NOW,
    });
    // Not expired yet: unfinished, with Retry, never "Upload failed."
    expect(items[0]).toMatchObject({ state: "failed", unconfirmed: true, expiresInDays: 2, error: "Upload not finished." });
    expect(items[1]).toMatchObject({ state: "expired", error: "Expired. Upload again." });
  });

  it("puts a video deleted after it was posted last, with its day (Story 36-9)", () => {
    const upload: LocalUpload = {
      key: "u1", kind: "video", file: new File(["x"], "clip.mp4"), state: "uploading", progress: 10,
      error: null, replaces: null, serverId: null,
    };
    const items = buildTrayItems({
      images: [image("a")],
      videos: [video("gone", { status: "removed", url: null, removed_at: "2027-01-09T17:00:00" }), video("v1")],
      featuredUrl: null, featuredAlt: null, uploads: [upload], now: NOW,
    });
    expect(items.map((i) => i.key)).toEqual(["image-a", "video-v1", "u1", "video-gone"]);
    expect(items[3]).toMatchObject({
      state: "removed", url: null, deletedLine: "Deleted on 9 Jan 2027.", unconfirmed: false, error: null,
    });
    expect(items[1].deletedLine).toBeNull();
    const soon = buildTrayItems({
      images: [], videos: [video("v1", { deletes_at: "2027-01-04T17:00:00Z" })],
      featuredUrl: null, featuredAlt: null, uploads: [], now: NOW,
    });
    expect(soon[0]).toMatchObject({ state: "ready", deletedLine: "Will be deleted on 4 Jan 2027." });
  });
});

describe("Used in", () => {
  const legs = [
    leg("linkedin", "video", ["v1"]),
    leg("instagram", "reel", ["v1"]),
    leg("x", "feed"),
    leg("threads", "feed"),
    leg("instagram", "carousel", ["a"], "published"),
  ];

  it("names feed posts by platform and other formats with the glossary label, sorted by name", () => {
    expect(legName("linkedin", "feed")).toBe("LinkedIn");
    expect(legName("instagram", "reel")).toBe("Instagram Reel");
    expect(legName("facebook_page", "story")).toBe("Facebook Story");
    expect(usedInLine(usesOf({ id: "v1", featured: false }, legs))).toBe("Used in: Instagram Reel, LinkedIn Video");
  });

  it("gives the featured image every feed post of an included platform", () => {
    const uses = usesOf({ id: "f", featured: true }, legs, ["x", "linkedin"]);
    expect(usedInLine(uses)).toBe("Used in: X");
    expect(usedInLine(usesOf({ id: "f", featured: true }, legs))).toBe("Used in: Threads, X");
  });

  it("counts a ref only on a leg whose format publishes media (backend format_uses_media)", () => {
    expect(["carousel", "multi_image", "story", "reel", "video", "document", "short"].every((f) => formatUsesMedia(f as never))).toBe(true);
    expect(["feed", "poll", "thread"].some((f) => formatUsesMedia(f as never))).toBe(false);
    expect(usedInLine(usesOf({ id: "v1", featured: false }, [leg("youtube", "short", ["v1"])]))).toBe("Used in: YouTube Short");
    // A feed or thread leg left with stale refs does not use the item.
    const stale = [leg("x", "thread", ["v1"]), leg("linkedin", "feed", ["v1"]), leg("instagram", "reel", ["v1"])];
    expect(usedInLine(usesOf({ id: "v1", featured: false }, stale))).toBe("Used in: Instagram Reel");
  });

  it("flags published only from the filtered uses, so a published feed leg of a hidden platform does not lock alt text", () => {
    const withHidden = [leg("threads", "feed", [], "published"), leg("x", "feed")];
    const uses = usesOf({ id: "f", featured: true }, withHidden, ["x"]);
    expect(uses.some((u) => u.published)).toBe(false);
    expect(usedInLine(uses)).toBe("Used in: X");
  });

  it("swaps only the one active, unpublished selection leg per platform", () => {
    const legs = [
      leg("instagram", "carousel", ["old"]),
      leg("instagram", "story", ["old"]),
      leg("linkedin", "multi_image", ["old"], "published"),
      leg("linkedin", "multi_image", ["old"]),
      leg("x", "feed", ["old"]),
      leg("facebook_page", "carousel", ["b"]),
    ];
    expect(legsToSwap(legs, "old").map((l) => `${l.platform}:${l.post_format}`)).toEqual(["instagram:carousel"]);
  });

  it("says Not used yet and flags a published use", () => {
    expect(usedInLine(usesOf({ id: "zzz", featured: false }, legs))).toBe("Not used yet");
    expect(usesOf({ id: "a", featured: false }, legs)[0]).toMatchObject({ name: "Instagram Carousel", published: true });
  });

  it("counts a video's cover as a use and swaps it with a replaced image (Story 36-8b)", () => {
    const reel = { ...leg("instagram", "reel", ["v"]), cover_media_id: "c", takes_cover: true };
    const posted = { ...leg("x", "video", ["v"], "published"), cover_media_id: "c", takes_cover: true };
    const cover = usesOf({ id: "c", featured: false }, [reel, posted]);
    expect(usedInLine(cover)).toBe("Used in: Instagram Reel cover, X Video cover");
    expect(cover.map((use) => use.cover)).toEqual([true, true]);
    expect(legsToSwap([reel, posted], "c").map((l) => l.platform)).toEqual(["instagram"]);
    expect(swappedSelection(reel, "c", "n")).toEqual([{ media_item_id: "v", caption: null }]);
  });

  it("counts no cover that a post does not take, or went out without (Story 36-8b)", () => {
    const noCover = { ...leg("facebook_page", "reel", ["v"]), cover_media_id: "c", takes_cover: false };
    const leftOut = { ...leg("x", "video", ["v"], "published"), cover_media_id: "c", takes_cover: true, cover_left_out: true };
    expect(usesOf({ id: "c", featured: false }, [noCover, leftOut])).toEqual([]);
    expect(openUses([noCover, leftOut], "c")).toEqual({ asMedia: false, asCover: false });
    // The server still keeps the file of a published post.
    expect(heldByPublishedPost("c", [noCover])).toBe(false);
    expect(heldByPublishedPost("c", [leftOut])).toBe(true);
    expect(heldByPublishedPost(null, [leftOut])).toBe(false);
  });

  it("counts use in a post and use as a cover apart (Story 36-8b)", () => {
    const reel = { ...leg("instagram", "reel", ["v"]), cover_media_id: "c", takes_cover: true };
    const slides = leg("linkedin", "multi_image", ["c"]);
    const posted = { ...leg("x", "video", ["v"], "published"), cover_media_id: "c", takes_cover: true };
    expect(usedInLine(usesOf({ id: "c", featured: false }, [reel, slides]))).toMatch(/Instagram Reel cover, LinkedIn/);
    expect(openUses([reel, slides], "c")).toEqual({ asMedia: true, asCover: true });
    expect(openUses([reel], "c")).toEqual({ asMedia: false, asCover: true });
    expect(openUses([slides], "c")).toEqual({ asMedia: true, asCover: false });
    expect(openUses([posted], "c")).toEqual({ asMedia: false, asCover: false });
  });

  it("joins names for the remove dialog", () => {
    expect(joinNames(["Instagram Reel"])).toBe("Instagram Reel");
    expect(joinNames(["Instagram Reel", "LinkedIn Video"])).toBe("Instagram Reel and LinkedIn Video");
    expect(joinNames(["X", "LinkedIn", "Threads"])).toBe("X, LinkedIn and Threads");
  });
});

describe("item helpers", () => {
  it("names an item by alt text, file name or untitled", () => {
    expect(itemName({ alt: "Spring banner", filename: null })).toBe("Spring banner");
    expect(itemName({ alt: " ", filename: "launch.mp4" })).toBe("launch.mp4");
    expect(itemName({ alt: null, filename: null })).toBe("untitled");
  });

  it("states the expiry in days", () => {
    expect(expiryLine(0)).toBe("Expires today");
    expect(expiryLine(1)).toBe("Expires in 1 day");
    expect(expiryLine(2)).toBe("Expires in 2 days");
  });

  it("swaps an image id in place and keeps its per-image text", () => {
    const state = { ...leg("instagram", "carousel", ["a", "old", "b"]), content: { caption: "c", slides: [{ caption: "one" }, { caption: "two" }, { caption: null }] } };
    expect(swappedSelection(state, "old", "new")).toEqual([
      { media_item_id: "a", caption: "one" },
      { media_item_id: "new", caption: "two" },
      { media_item_id: "b", caption: null },
    ]);
  });
});

describe("video asset helpers (moved from the Campaign video panel)", () => {
  it("formats bytes, length and a duration clock", () => {
    expect(formatBytes(1_000_000_000)).toBe("1 GB");
    expect(formatBytes(20_000_000)).toBe("20 MB");
    expect(formatLength(65)).toBe("1 minute 5 seconds");
    expect(formatLength(30)).toBe("30 seconds");
    expect(formatClock(24)).toBe("0:24");
    expect(formatClock(65)).toBe("1:05");
    expect(formatClock(3723)).toBe("1:02:03");
  });

  it("refuses other types and oversized files from the server rules", () => {
    expect(uploadProblem(new File(["x"], "clip.webm", { type: "video/webm" }), limits)).toMatch(/MP4 or MOV/);
    const big = new File(["x"], "clip.mp4", { type: "video/mp4" });
    Object.defineProperty(big, "size", { value: 1_500_000_000 });
    expect(uploadProblem(big, limits)).toBe("This video is 1.5 GB. Videos can be at most 1 GB.");
    expect(uploadProblem(new File(["x"], "clip.mov", { type: "video/quicktime" }), limits)).toBeNull();
  });

  it("knows expired and expiring pending uploads", () => {
    const pending = video("p", { status: "pending", expires_at: new Date(NOW + 3 * DAY).toISOString() });
    expect(isExpired(pending, NOW)).toBe(false);
    expect(expiresInDays(pending, NOW)).toBe(3);
    expect(expiresInDays({ ...pending, expires_at: new Date(NOW + 4 * DAY).toISOString() }, NOW)).toBeNull();
    expect(expiresInDays({ ...pending, expires_at: new Date(NOW + 1000).toISOString() }, NOW)).toBe(0);
    expect(isExpired({ ...pending, expires_at: null }, NOW)).toBe(true);
    expect(expiresInDays(video("r"), NOW)).toBeNull();
  });

  it("warns when no connected format accepts the length", () => {
    const reel = {
      platform: "instagram", post_format: "reel", blocker: null,
      limits: { min_duration_seconds: 3, max_duration_seconds: 900 },
    } as never;
    expect(lengthWarning(30, [reel])).toBeNull();
    expect(lengthWarning(1200, [reel])).toMatch(/20 minutes long, which none of your connected video formats accepts/);
  });
});
