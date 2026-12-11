import { describe, it, expect } from "vitest";
import {
  buildCalendarEntries,
  dayCellLabel,
  dayStripLabel,
  entryAccessibleName,
  groupEntriesByDay,
  monthRange,
  parseMonthParam,
  parsePlatformParam,
  toDateKey,
} from "@/lib/calendarEntries";
import type { CampaignListItem, CampaignListPost } from "@/lib/types";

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

describe("labels and ranges", () => {
  it("groups by local day", () => {
    const entries = buildCalendarEntries([campaign()], null, NOW);
    const key = toDateKey(entries[0].at);
    expect(groupEntriesByDay(entries).get(key)).toHaveLength(1);
  });

  it("labels day cells and strip days with the post count", () => {
    const date = new Date(2026, 5, 17);
    expect(dayCellLabel(date, 2)).toBe("June 17, 2026, 2 posts");
    expect(dayCellLabel(date, 1)).toBe("June 17, 2026, 1 post");
    expect(dayCellLabel(date, 0)).toBe("June 17, 2026, no posts");
    expect(dayStripLabel(date, 0)).toBe("Wednesday, June 17, 2026, no posts");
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
