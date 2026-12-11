import { describe, it, expect } from "vitest";
import {
  contentFieldErrors,
  draftChanges,
  hasCaption,
  limitErrors,
  pollDuration,
  pruneSentDraft,
  reindexErrors,
  savedPoll,
  savedThread,
  selectionItems,
} from "@/lib/postDrafts";
import type { CampaignPostFormatState } from "@/lib/types";

function state(extra: Partial<CampaignPostFormatState>): CampaignPostFormatState {
  return { platform: "x", post_format: "feed", available_formats: ["feed"], locked: false, ...extra };
}

describe("saved values", () => {
  it("reads a Thread and a Poll, with empty fields when nothing is written", () => {
    expect(savedThread(state({ post_format: "thread", content: { posts: [{ text: "a" }, { text: "b" }] } }))).toEqual(["a", "b"]);
    expect(savedThread(state({ post_format: "thread", content: {} }))).toEqual([""]);
    expect(savedPoll(state({ post_format: "poll", content: {} }))).toEqual({ question: "", options: ["", ""] });
  });

  it("has a caption for media formats except a Story or a format without text", () => {
    expect(hasCaption(state({ platform: "instagram", post_format: "carousel" }))).toBe(true);
    expect(hasCaption(state({ platform: "instagram", post_format: "reel" }))).toBe(true);
    expect(hasCaption(state({ platform: "instagram", post_format: "story" }))).toBe(false);
    expect(hasCaption(state({ post_format: "multi_image", media_limits: { min_items: 1, max_items: 4, text_supported: false } }))).toBe(false);
    expect(hasCaption(state({ post_format: "feed" }))).toBe(false);
  });
});

describe("draftChanges", () => {
  const carousel = state({
    platform: "instagram",
    post_format: "carousel",
    media_refs: ["m1", "m2"],
    content: { caption: "saved", slides: [{ caption: "alt one" }, { caption: "" }] },
  });

  it("is null when the draft matches the saved values", () => {
    expect(draftChanges(carousel, { caption: "saved", slides: { m1: "alt one" } })).toBeNull();
    expect(draftChanges(carousel, undefined)).toBeNull();
  });

  it("reports a changed caption and changed alt text", () => {
    expect(draftChanges(carousel, { caption: "new" })).toEqual({ caption: "new" });
    expect(draftChanges(carousel, { slides: { m2: "alt two" } })).toEqual({ slides: { m2: "alt two" } });
  });

  it("ignores a draft of another format", () => {
    expect(draftChanges(carousel, { thread: ["x"] })).toBeNull();
    const thread = state({ post_format: "thread", content: { posts: [{ text: "a" }] } });
    expect(draftChanges(thread, { thread: ["a", "b"] })).toEqual({ thread: ["a", "b"] });
    expect(draftChanges(thread, { caption: "x" })).toBeNull();
  });

  it("builds the media items in order, keeping each caption", () => {
    expect(selectionItems(carousel, ["m2", "m1"], { m2: "new alt" })).toEqual([
      { media_item_id: "m2", caption: "new alt" },
      { media_item_id: "m1", caption: "alt one" },
    ]);
  });
});

describe("errors", () => {
  it("refuses post text over the platform limit before sending", () => {
    const reel = state({ platform: "x", post_format: "video" });
    expect(limitErrors(reel, { caption: "a".repeat(281) }).caption).toBe("1 character over the limit. Shorten it to save.");
    expect(limitErrors(reel, { caption: "ok" })).toEqual({});
  });

  it("places Thread and Poll messages at their fields", () => {
    expect(contentFieldErrors(["Part 2 needs text."], { thread: ["a", ""] })).toEqual({ "part-1": "Part 2 needs text." });
    expect(contentFieldErrors(["Thread post 1 is over the 280 character limit for X."], { thread: ["a"] })).toEqual({
      "part-0": "Thread post 1 is over the 280 character limit for X.",
    });
    expect(
      contentFieldErrors(
        ["The poll question is over the 280 character limit for X.", "Poll option 3 is over the 25 character limit for X."],
        { poll: { question: "q", options: ["a", "b", "c"] } },
      ),
    ).toEqual({
      question: "The poll question is over the 280 character limit for X.",
      "choice-2": "Poll option 3 is over the 25 character limit for X.",
    });
    expect(contentFieldErrors(["Each choice needs text."], { poll: { question: "q", options: ["a", ""] } })).toEqual({
      "choice-1": "Write this choice, or remove it.",
    });
    expect(contentFieldErrors(["A poll needs between 2 and 4 options."], { poll: { question: "q", options: ["a"] } })).toEqual({
      general: "A poll needs between 2 and 4 options.",
    });
  });
});

describe("after a save", () => {
  it("drops only the sent fields that still hold the sent value", () => {
    const sent = { caption: "a", slides: { m1: "one", m2: "two" } };
    expect(pruneSentDraft({ caption: "a", slides: { m1: "one", m2: "two" } }, sent)).toBeUndefined();
    expect(pruneSentDraft({ caption: "ab", slides: { m1: "one", m2: "two!" } }, sent)).toEqual({
      caption: "ab",
      slides: { m2: "two!" },
    });
    expect(pruneSentDraft({ thread: ["x", "y"] }, { thread: ["x"] })).toEqual({ thread: ["x", "y"] });
    expect(pruneSentDraft({ poll: { question: "Q", options: ["a", "b"] } }, { poll: { question: "Q", options: ["a", "b"] } })).toBeUndefined();
    expect(pruneSentDraft(undefined, sent)).toBeUndefined();
  });
});

describe("reindexErrors", () => {
  it("drops the removed field's error and moves the later ones up", () => {
    expect(
      reindexErrors({ "part-0": "zero", "part-1": "one", "part-3": "three", general: "g", question: "q" }, "part", 1),
    ).toEqual({ "part-0": "zero", "part-2": "three", general: "g", question: "q" });
    expect(reindexErrors({ "choice-2": "c" }, "choice", 0)).toEqual({ "choice-1": "c" });
  });
});

describe("pollDuration", () => {
  const limits = [{ post_format: "poll" as const, poll: { min_options: 2, max_options: 4, max_question_chars: 140, max_option_chars: 30, default_duration_minutes: 1440 } }];
  it("keeps the saved duration, else uses the platform default", () => {
    expect(pollDuration(state({ post_format: "poll", content: { duration_minutes: 60 } as CampaignPostFormatState["content"], format_limits: limits }))).toBe(60);
    expect(pollDuration(state({ post_format: "poll", content: {}, format_limits: limits }))).toBe(1440);
    expect(pollDuration(state({ post_format: "poll", content: {} }))).toBeUndefined();
  });
});
