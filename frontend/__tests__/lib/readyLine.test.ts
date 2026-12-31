import { describe, it, expect } from "vitest";
import { isPostReady, notReadyText, readyLine, WAITING_FOR_VIDEO, type ReadyLineMedia } from "@/lib/readyLine";
import type { CampaignPostFormatState } from "@/lib/types";

function state(overrides: Partial<CampaignPostFormatState>): CampaignPostFormatState {
  return { platform: "instagram", post_format: "feed", available_formats: ["feed"], locked: false, ...overrides };
}

const media: Record<string, ReadyLineMedia> = {
  v1: { kind: "video", durationSeconds: 24, ready: true },
  v2: { kind: "video", durationSeconds: 30, ready: false },
  i1: { kind: "image" },
  i2: { kind: "image" },
};
const ctx = { media: (id: string) => media[id] };

describe("readyLine (kit 6.3, s22)", () => {
  it("names a ready Reel with its video length", () => {
    expect(readyLine(state({ post_format: "reel", media_refs: ["v1"] }), ctx)).toEqual({
      tone: "ready",
      text: "Ready: Reel with a 0:24 video.",
    });
  });

  it("says who will see a Short (Story 32-5)", () => {
    const short = (content: CampaignPostFormatState["content"]) =>
      readyLine(state({ platform: "youtube", post_format: "short", media_refs: ["v1"], content }), ctx).text;
    const saved = { title: "T", caption: "", made_for_kids: null, altered_content: false };
    expect(short({ ...saved, visibility: "public" })).toBe("Ready: Short with a 0:24 video. It will be public.");
    expect(short({ ...saved, visibility: "unlisted" })).toBe("Ready: Short with a 0:24 video. It will be unlisted.");
    expect(short({ ...saved, visibility: "private" })).toBe("Ready: Short with a 0:24 video. It will be private.");
  });

  it("says that a Reel goes out as a Trial Reel (Story 36-8b)", () => {
    expect(readyLine(state({ post_format: "reel", media_refs: ["v1"], trial: "manual" }), ctx).text).toBe(
      "Ready: Trial Reel with a 0:24 video.",
    );
  });

  it("joins the backend messages after Not ready", () => {
    const line = readyLine(
      state({ post_format: "reel", validation: { valid: false, messages: ["A Reel needs a video.", "Add a caption."] } }),
      ctx,
    );
    expect(line).toEqual({ tone: "not_ready", text: "Not ready: a Reel needs a video; add a caption." });
  });

  it("never says Ready for a post with a deleted video, in a Reel or a Carousel (Story 36-9)", () => {
    const gone = { media: (id: string) => (id === "gone" ? { kind: "video" as const, ready: true, removed: true } : media[id]) };
    const text = "Not ready: this video was deleted after it was posted. Upload it again or choose another.";
    expect(readyLine(state({ post_format: "reel", media_refs: ["gone"] }), gone)).toEqual({ tone: "not_ready", text });
    expect(readyLine(state({ post_format: "carousel", media_refs: ["i1", "gone"] }), gone).text).toBe(text);
  });

  it("waits while a chosen video processes, before any other verdict", () => {
    const line = readyLine(
      state({ post_format: "reel", media_refs: ["v2"], validation: { valid: false, messages: ["x"] } }),
      ctx,
    );
    expect(line).toEqual({ tone: "waiting", text: WAITING_FOR_VIDEO });
  });

  it("counts carousel items by kind", () => {
    expect(readyLine(state({ post_format: "carousel", media_refs: ["i1", "i2"] }), ctx).text).toBe(
      "Ready: Carousel with 2 images.",
    );
    expect(readyLine(state({ post_format: "carousel", media_refs: ["i1", "v1"] }), ctx).text).toBe(
      "Ready: Carousel with 2 items.",
    );
  });

  it("describes a Post with or without the featured image", () => {
    expect(readyLine(state({}), {}).text).toBe("Ready: Post.");
    expect(readyLine(state({}), { hasFeaturedImage: true }).text).toBe("Ready: Post with an image.");
  });

  it("counts Thread parts and Poll choices", () => {
    expect(readyLine(state({ platform: "x", post_format: "thread", content: { posts: [{ text: "a" }, { text: "b" }] } })).text).toBe(
      "Ready: Thread with 2 parts.",
    );
    expect(
      readyLine(state({ platform: "x", post_format: "poll", content: { question: "Q", options: ["a", "b", "c"] } as CampaignPostFormatState["content"] })).text,
    ).toBe("Ready: Poll with 3 choices.");
  });

  it("lowercases each message's first word, but keeps names", () => {
    expect(notReadyText(["Add a caption.", "LinkedIn needs a reconnect.", "X allows 280 characters.", "Instagram needs an image."])).toBe(
      "Not ready: add a caption; LinkedIn needs a reconnect; X allows 280 characters; Instagram needs an image.",
    );
    expect(
      notReadyText(["A Reel needs a video", "TikTok is not connected", "Reel needs a cover", "Post text is 12 characters over the X limit."]),
    ).toBe("Not ready: a Reel needs a video; TikTok is not connected; Reel needs a cover; post text is 12 characters over the X limit.",
    );
  });

  it("treats publish_ready false as not ready, with a fallback sentence", () => {
    expect(isPostReady(state({ publish_ready: false }))).toBe(false);
    expect(notReadyText([])).toBe("Not ready: this format cannot publish yet.");
  });
});
