import { describe, it, expect } from "vitest";
import {
  buildCalendarEntries,
  dayCellLabel,
  dayStripLabel,
  entryAccessibleName,
  entryTimeText,
  groupEntriesByDay,
  monthRange,
  parseMonthParam,
  parsePlatformParam,
  toDateKey,
} from "@/lib/calendarEntries";
import type { ArticleListItem, CampaignListItem, CampaignListPost } from "@/lib/types";

const NOW = new Date("2026-07-01T12:00:00Z");

function post(overrides: Partial<CampaignListPost> = {}): CampaignListPost {
  return {
    platform: "instagram",
    post_format: "reel",
    status: "published",
    permalink: null,
    published_at: "2026-07-14T09:02:00",
    scheduled_at: null,
    ...overrides,
  };
}

function campaign(overrides: Partial<CampaignListItem> = {}): CampaignListItem {
  return {
    id: "c1",
    client_id: "client",
    generation_job_status: null,
    brain_dump: "",
    blog_html: null,
    x_post: null,
    linkedin_post: null,
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    image_url: null,
    image_alt: null,
    status: "published",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    campaign_type: "blog_full",
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    created_at: "2026-07-01T00:00:00",
    updated_at: "2026-07-17T00:00:00",
    title: "Spring launch",
    source: "notes",
    published_at: "2026-07-14T09:02:00",
    posts: [post()],
    thumbnail: null,
    ...overrides,
  };
}

describe("buildCalendarEntries", () => {
  it("places a published post at its published_at (naive UTC), never updated_at", () => {
    const [entry] = buildCalendarEntries([campaign()], null, NOW);
    expect(entry.at.toISOString()).toBe("2026-07-14T09:02:00.000Z");
    expect(entry.kind).toBe("published");
    expect(entry.label).toBe("Instagram Reel");
    expect(entry.held).toBe(false);
  });

  it("places scheduled posts at scheduled_at and skips posts without a time", () => {
    const entries = buildCalendarEntries(
      [
        campaign({
          status: "approved",
          posts: [
            post({ platform: "linkedin", post_format: "feed", status: "pending", published_at: null, scheduled_at: "2026-07-20T09:00:00" }),
            post({ platform: "x", post_format: "feed", status: "pending", published_at: null }),
            post({ platform: "threads", post_format: "feed", status: "failed", published_at: null }),
          ],
        }),
      ],
      null,
      NOW,
    );
    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({ platform: "linkedin", label: "LinkedIn Post", kind: "scheduled" });
  });

  it("shows every post at its own time, also a failed one that has a new time", () => {
    const own = (platform: string, day: number, over: Partial<CampaignListPost> = {}) =>
      post({
        platform,
        post_format: "feed",
        status: "pending",
        published_at: null,
        scheduled_at: `2026-07-${day}T09:00:00`,
        ...over,
      });
    const entries = buildCalendarEntries(
      [
        campaign({
          status: "approved",
          scheduled_at: "2026-07-20T09:00:00",
          posts: [own("x", 22), own("linkedin", 20), own("threads", 21, { status: "failed" })],
          failed_platforms: ["threads"],
        }),
      ],
      null,
      NOW,
    );
    expect(entries.map((e) => [e.platform, e.kind, e.at.toISOString().slice(0, 10)])).toEqual([
      ["linkedin", "scheduled", "2026-07-20"],
      ["threads", "scheduled", "2026-07-21"],
      ["x", "scheduled", "2026-07-22"],
    ]);
  });

  it("says that a time which has passed was due", () => {
    const at = (scheduled_at: string) =>
      buildCalendarEntries(
        [
          campaign({
            status: "approved",
            scheduled_at,
            posts: [post({ platform: "linkedin", post_format: "feed", status: "pending", published_at: null, scheduled_at })],
          }),
        ],
        null,
        NOW,
      )[0];
    const day = 24 * 60 * 60 * 1000;
    const late = at(new Date(NOW.getTime() - day).toISOString());
    expect(entryAccessibleName(late)).toMatch(/^Spring launch, LinkedIn Post, was due \d/);
    expect(entryTimeText(late)).toMatch(/^was due \d{1,2}:\d{2} (AM|PM)$/);
    expect(entryTimeText(at(new Date(NOW.getTime() + day).toISOString()))).toMatch(/^scheduled \d/);
  });

  it("marks posts of a Needs review Campaign with a time as held", () => {
    const [entry] = buildCalendarEntries(
      [
        campaign({
          status: "pending_approval",
          scheduled_at: "2026-07-20T09:00:00",
          posts: [post({ status: "pending", published_at: null, scheduled_at: "2026-07-20T09:00:00" })],
        }),
      ],
      null,
      NOW,
    );
    expect(entry.held).toBe(true);
    expect(entryAccessibleName(entry)).toMatch(/^Spring launch, Instagram Reel, scheduled .+, needs review$/);
  });

  it("gives a blog-only Campaign one Blog entry, hidden by a platform filter", () => {
    const blog = campaign({ posts: [], published_at: "2026-07-09T15:00:00" });
    const [entry] = buildCalendarEntries([blog], null, NOW);
    expect(entry).toMatchObject({ platform: null, label: "Blog", kind: "published" });
    expect(buildCalendarEntries([blog], "x", NOW)).toHaveLength(0);
  });

  it("uses the Campaign time for a scheduled blog-only Campaign, but not a rejected one", () => {
    const scheduled = campaign({ status: "approved", posts: [], published_at: null, scheduled_at: "2026-07-10T08:00:00" });
    expect(buildCalendarEntries([scheduled], null, NOW)[0]).toMatchObject({ label: "Blog", kind: "scheduled" });
    expect(buildCalendarEntries([{ ...scheduled, status: "rejected" }], null, NOW)).toHaveLength(0);
  });

  it("never gives a social-only Campaign a Blog entry", () => {
    expect(buildCalendarEntries([campaign({ campaign_type: "social_only", posts: [] })], null, NOW)).toHaveLength(0);
  });

  it("keeps only the filtered platform and sorts by time", () => {
    const entries = buildCalendarEntries(
      [
        campaign({
          posts: [
            post({ platform: "x", post_format: "feed", published_at: "2026-07-15T10:00:00" }),
            post({ platform: "instagram", published_at: "2026-07-14T10:00:00" }),
          ],
        }),
      ],
      null,
      NOW,
    );
    expect(entries.map((e) => e.platform)).toEqual(["instagram", "x"]);
    expect(buildCalendarEntries([campaign()], "x", NOW)).toHaveLength(0);
  });

  it("falls back to the derived title when the server title is empty", () => {
    const [entry] = buildCalendarEntries([campaign({ title: "", blog_html: "<h1>From the article</h1>" })], null, NOW);
    expect(entry.title).toBe("From the article");
  });
});

describe("Blog entries from articles", () => {
  function article(overrides: Partial<ArticleListItem> = {}): ArticleListItem {
    return {
      id: "a1",
      slug: "spring",
      title: "Spring article",
      status: "hidden",
      published_at: "2026-07-01T00:00:00",
      updated_at: "2026-07-01T00:00:00",
      scheduled_at: "2026-07-20T09:00:00",
      first_published_at: null,
      origin: "campaign",
      campaign_id: "c1",
      featured_image_url: null,
      featured_image_alt: null,
      live_url: null,
      ...overrides,
    };
  }
  const withBlog = (overrides: Partial<CampaignListItem> = {}) =>
    campaign({
      status: "approved",
      posts: [],
      published_at: null,
      article_id: "a1",
      article_status: "hidden",
      article_scheduled_at: "2026-07-20T09:00:00",
      ...overrides,
    });

  it("gives one article one entry, never a second one from its Campaign", () => {
    const entries = buildCalendarEntries([withBlog()], null, NOW, [article()]);
    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({ href: "/articles/a1", label: "Blog", kind: "scheduled", held: false });

    const out = buildCalendarEntries(
      [withBlog({ status: "published", published_at: "2026-07-14T09:00:00", article_status: "published", article_scheduled_at: null })],
      null,
      NOW,
      [article({ status: "published", scheduled_at: null, published_at: "2026-07-14T09:00:00" })],
    );
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ href: "/articles/a1", kind: "published" });
  });

  it("shows the posts and the Blog of one Campaign, each at its own time", () => {
    const entries = buildCalendarEntries(
      [withBlog({ posts: [post({ platform: "x", post_format: "feed", status: "pending", published_at: null, scheduled_at: "2026-07-18T09:00:00" })] })],
      null,
      NOW,
      [article()],
    );
    expect(entries.map((e) => [e.label, e.href])).toEqual([
      ["X Post", "/campaigns/c1"],
      ["Blog", "/articles/a1"],
    ]);
  });

  it("falls back to the Campaign's Blog time when the articles did not load", () => {
    const [entry, ...rest] = buildCalendarEntries([withBlog()], null, NOW, null);
    expect(rest).toHaveLength(0);
    expect(entry).toMatchObject({ href: "/articles/a1", label: "Blog", kind: "scheduled" });
  });

  it("holds an article whose Campaign needs review, also when that Campaign is not in the range", () => {
    const [entry, ...rest] = buildCalendarEntries([], null, NOW, [article({ campaign_status: "pending_approval" })]);
    expect(rest).toHaveLength(0);
    expect(entry.held).toBe(true);
    expect(buildCalendarEntries([], null, NOW, [article({ campaign_status: "approved" })])[0].held).toBe(false);
  });

  it("leaves out an article whose Campaign was rejected: it does not go out", () => {
    expect(buildCalendarEntries([], null, NOW, [article({ campaign_status: "rejected" })])).toHaveLength(0);
    expect(buildCalendarEntries([withBlog({ status: "rejected" })], null, NOW, null)).toHaveLength(0);
  });

  it("never shows a hidden article as published, with the articles loaded or not", () => {
    const hiddenAgain = withBlog({
      status: "published",
      published_at: "2026-07-14T09:00:00",
      article_status: "hidden",
      article_scheduled_at: null,
    });
    const hidden = article({ scheduled_at: null, published_at: "2026-07-14T09:00:00" });
    expect(buildCalendarEntries([hiddenAgain], null, NOW, [hidden])).toHaveLength(0);
    expect(buildCalendarEntries([hiddenAgain], null, NOW, null)).toHaveLength(0);
  });

  it("leaves out hidden articles without a time, and every article under a platform filter", () => {
    expect(buildCalendarEntries([], null, NOW, [article({ scheduled_at: null })])).toHaveLength(0);
    expect(buildCalendarEntries([], "x", NOW, [article()])).toHaveLength(0);
  });
});

describe("labels and ranges", () => {
  it("groups by local day", () => {
    const entries = buildCalendarEntries([campaign()], null, NOW);
    const key = toDateKey(entries[0].at);
    expect(groupEntriesByDay(entries).get(key)).toHaveLength(1);
  });

  it("labels day cells and strip days with what they hold, articles by name", () => {
    const date = new Date(2026, 5, 17);
    const social = { platform: "x" };
    const blog = { platform: null };
    expect(dayCellLabel(date, [social, social])).toBe("June 17, 2026, 2 posts");
    expect(dayCellLabel(date, [social])).toBe("June 17, 2026, 1 post");
    expect(dayCellLabel(date, [blog])).toBe("June 17, 2026, 1 article");
    expect(dayCellLabel(date, [social, blog, blog])).toBe("June 17, 2026, 1 post and 2 articles");
    expect(dayCellLabel(date, [])).toBe("June 17, 2026, nothing");
    expect(dayStripLabel(date, [])).toBe("Wednesday, June 17, 2026, nothing");
  });

  it("builds the local month range, to exclusive", () => {
    const { from, to } = monthRange(2026, 11);
    expect(new Date(from).getTime()).toBe(new Date(2026, 11, 1).getTime());
    expect(new Date(to).getTime()).toBe(new Date(2027, 0, 1).getTime());
  });

  it("parses the month and platform params defensively", () => {
    expect(parseMonthParam("2026-03", NOW)).toEqual({ year: 2026, month: 2 });
    expect(parseMonthParam("2026-13", NOW)).toEqual({ year: NOW.getFullYear(), month: NOW.getMonth() });
    expect(parseMonthParam("1969-12", NOW)).toEqual({ year: NOW.getFullYear(), month: NOW.getMonth() });
    expect(parseMonthParam("1970-01", NOW)).toEqual({ year: 1970, month: 0 });
    expect(parseMonthParam("nope", NOW)).toEqual({ year: NOW.getFullYear(), month: NOW.getMonth() });
    expect(parsePlatformParam("instagram")).toBe("instagram");
    expect(parsePlatformParam("wordpress")).toBeNull();
    expect(parsePlatformParam(null)).toBeNull();
  });
});

describe("a post with an unknown result", () => {
  const SENT = "2026-07-01T09:00:00";
  const unknown = post({ platform: "linkedin", post_format: "video", status: "failed", published_at: null });
  const sent = (overrides: Partial<CampaignListItem> = {}) =>
    buildCalendarEntries(
      [
        campaign({
          status: "partially_published",
          posts: [unknown],
          scheduled_at: SENT,
          unknown_result_platforms: ["linkedin"],
          ...overrides,
        }),
      ],
      null,
      NOW,
    );

  it("stands at the time it was sent, says so, and opens its question", () => {
    const [entry] = sent();
    expect(entry).toMatchObject({ kind: "sent", href: "/campaigns/c1#post-linkedin", held: false });
    expect(entry.at.toISOString()).toBe("2026-07-01T09:00:00.000Z");
    expect(entryAccessibleName(entry)).toMatch(/^Spring launch, LinkedIn Video, sent .*, may be live$/);
    // The post's own time counts first, and it is not Scheduled any more.
    const [own] = sent({ posts: [{ ...unknown, status: "pending", scheduled_at: "2026-07-01T08:00:00" }] });
    expect(own.kind).toBe("sent");
    expect(own.at.toISOString()).toBe("2026-07-01T08:00:00.000Z");
  });

  it("stands at its own sent_at before any planned time", () => {
    const [entry] = sent({
      posts: [{ ...unknown, sent_at: "2026-07-01T07:30:00", scheduled_at: "2026-07-01T07:00:00" }],
    });
    expect(entry.at.toISOString()).toBe("2026-07-01T07:30:00.000Z");
    // Without it: the post's own time, then the Campaign's.
    const [planned] = sent({ posts: [{ ...unknown, sent_at: null, scheduled_at: "2026-07-01T07:00:00" }] });
    expect(planned.at.toISOString()).toBe("2026-07-01T07:00:00.000Z");
  });

  it("is left out without a time it was sent at, and when the platform was removed", () => {
    expect(sent({ scheduled_at: null })).toEqual([]);
    expect(sent({ scheduled_at: "2026-07-20T09:00:00" })).toEqual([]);
    expect(sent({ excluded_platforms: ["linkedin"] })).toEqual([]);
    // A real failure, or a server without the field, gives no entry, as before.
    expect(sent({ unknown_result_platforms: undefined })).toEqual([]);
  });
});
