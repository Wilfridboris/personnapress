import { describe, it, expect } from "vitest";
import {
  canChangeMedia,
  mediaLockedReason,
  notReadyReason,
  willBeLeftOut,
  type RoadmapPost,
} from "@/components/roadmap/postFormat";

function post(extra: Partial<RoadmapPost> = {}): RoadmapPost {
  return {
    id: "c1",
    campaign_type: "instagram",
    platform_hint: "instagram",
    x_post: null,
    linkedin_post: null,
    facebook_post: null,
    instagram_caption: "Hi",
    blog_title: null,
    image_url: null,
    status: "pending_approval",
    scheduled_for: "2099-01-05T09:00:00",
    platform: "instagram",
    post_format: "reel",
    video: null,
    fit: null,
    video_formats: ["feed", "reel"],
    ...extra,
  };
}

const ready = { id: "v1", url: "u", status: "ready", duration_seconds: 10 };

describe("notReadyReason", () => {
  it("names each kind", () => {
    expect(notReadyReason(post())?.kind).toBe("missing");
    expect(notReadyReason(post({ video: { ...ready, status: "pending" } }))).toEqual({
      kind: "processing",
      text: "Not ready: the video is still processing.",
    });
    expect(notReadyReason(post({ video: { ...ready, status: "failed" } }))).toEqual({
      kind: "dead",
      text: "Not ready: choose another video for this Reel.",
    });
    expect(notReadyReason(post({ video: { ...ready, url: null, status: "removed" } }))).toEqual({
      kind: "dead",
      text: "Not ready: this video was deleted after it was posted. Upload it again or choose another.",
    });
    expect(
      notReadyReason(post({ video: ready, fit: { fits: false, messages: ["Too long."], blocker: null } })),
    ).toEqual({ kind: "unfit", text: "Not ready: Too long." });
    expect(notReadyReason(post({ video: ready, fit: { fits: true, messages: [], blocker: null } }))).toBeNull();
    expect(notReadyReason(post({ post_format: "feed" }))).toBeNull();
  });
});

describe("willBeLeftOut", () => {
  it("is true only for a video format without a ready, fitting video", () => {
    expect(willBeLeftOut(post())).toBe(true);
    expect(willBeLeftOut(post({ video: { ...ready, status: "pending" } }))).toBe(true);
    expect(willBeLeftOut(post({ video: ready, fit: { fits: true, messages: [], blocker: null } }))).toBe(false);
    expect(willBeLeftOut(post({ post_format: "feed" }))).toBe(false);
    expect(willBeLeftOut(post({ status: "rejected" }))).toBe(false);
  });
});

describe("canChangeMedia", () => {
  it("follows the backend rule", () => {
    expect(canChangeMedia(post(), "ready")).toBe(true);
    expect(canChangeMedia(post(), "approved")).toBe(false);
    expect(canChangeMedia(post({ scheduled_for: null }), "approved")).toBe(true);
    expect(canChangeMedia(post({ status: "approved", scheduled_for: null }), "approved")).toBe(true);
    expect(canChangeMedia(post({ scheduled_for: null }), "generating")).toBe(false);
    expect(canChangeMedia(post({ status: "published" }), "ready")).toBe(false);
    expect(canChangeMedia(post({ status: "rejected" }), "ready")).toBe(false);
    expect(mediaLockedReason(post(), "approved")).toBe("This post is scheduled, so its format and video are fixed.");
  });
});
