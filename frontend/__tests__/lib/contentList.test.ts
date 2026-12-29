import { describe, expect, it } from "vitest";
import { postChipLabel, postChipStatus, rowTimes, shownPosts } from "@/lib/contentList";
import type { CampaignListItem, CampaignListPost } from "@/lib/types";

const NOW = new Date(2026, 5, 17, 12, 0);
const at = (day: number) => new Date(2026, 5, day, 9, 0).toISOString();

const waitingPost = (scheduled_at: string | null) =>
  ({ platform: "x", post_format: "feed", status: "pending", permalink: null, published_at: null, scheduled_at }) as CampaignListPost;

function row(overrides: Partial<CampaignListItem> = {}): CampaignListItem {
  return {
    id: "c1",
    status: "approved",
    scheduled_at: null,
    article_scheduled_at: null,
    published_at: null,
    created_at: new Date(2026, 5, 1).toISOString(),
    posts: [],
    ...overrides,
  } as CampaignListItem;
}
const labels = (campaign: CampaignListItem) => rowTimes(campaign, NOW).map((t) => t.label);

describe("rowTimes", () => {
  it("names the Blog when only the Blog is scheduled", () => {
    expect(labels(row({ article_scheduled_at: at(18) }))).toEqual(["Blog scheduled Thu 18 Jun 2026, 9:00 AM"]);
  });

  it("shows both times, the earlier one first, when they differ", () => {
    expect(labels(row({ posts: [waitingPost(at(19))], article_scheduled_at: at(18) }))).toEqual([
      "Blog scheduled Thu 18 Jun 2026, 9:00 AM",
      "Scheduled Fri 19 Jun 2026, 9:00 AM",
    ]);
    expect(labels(row({ posts: [waitingPost(at(18))], article_scheduled_at: at(19) }))).toEqual([
      "Scheduled Thu 18 Jun 2026, 9:00 AM",
      "Blog scheduled Fri 19 Jun 2026, 9:00 AM",
    ]);
  });

  it("says one time for both when they are the same", () => {
    expect(labels(row({ posts: [waitingPost(at(18))], article_scheduled_at: at(18) }))).toEqual([
      "Posts and Blog scheduled Thu 18 Jun 2026, 9:00 AM",
    ]);
  });

  it("keeps a passed Blog time by name, also on a held Campaign", () => {
    for (const status of ["approved", "pending_approval"] as const) {
      expect(labels(row({ status, article_scheduled_at: at(16) }))).toEqual(["Blog was due Tue 16 Jun 2026, 9:00 AM"]);
    }
  });

  it("shows the Blog that still waits after the posts were published", () => {
    expect(labels(row({ status: "published", published_at: at(16), article_scheduled_at: at(18) }))).toEqual([
      "Published Tue 16 Jun 2026, 9:00 AM",
      "Blog scheduled Thu 18 Jun 2026, 9:00 AM",
    ]);
  });

  it("names what goes out next while the posts have different times", () => {
    const posts = [{ ...waitingPost(at(19)), platform: "linkedin" }, waitingPost(at(18))] as CampaignListPost[];
    expect(labels(row({ posts }))).toEqual(["Goes out next: X Post, Thu 18 Jun 2026, 9:00 AM"]);
    // The Blog at the same minute goes along; at another time it keeps its own line.
    expect(labels(row({ posts, article_scheduled_at: at(18) }))).toEqual([
      "Goes out next: X Post, Blog, Thu 18 Jun 2026, 9:00 AM",
    ]);
    expect(labels(row({ posts, article_scheduled_at: at(20) }))).toEqual([
      "Goes out next: X Post, Thu 18 Jun 2026, 9:00 AM",
      "Blog scheduled Sat 20 Jun 2026, 9:00 AM",
    ]);
  });

  it("says that a passed time was due, for the posts as for the Blog", () => {
    const late = [{ ...waitingPost(at(19)), platform: "linkedin" }, waitingPost(at(16))] as CampaignListPost[];
    expect(labels(row({ posts: late }))).toEqual(["Was due: X Post, Tue 16 Jun 2026, 9:00 AM"]);
    expect(labels(row({ posts: [waitingPost(at(16))] }))).toEqual(["Was due: Tue 16 Jun 2026, 9:00 AM"]);
  });

  it("says what is out and what goes out next while part of it waits", () => {
    const out = { ...waitingPost(null), platform: "linkedin", status: "published" } as CampaignListPost;
    const again = { ...waitingPost(at(18)), status: "failed" } as CampaignListPost;
    const c = row({ published_at: at(16), scheduled_at: at(18), posts: [out, again], failed_platforms: ["x"] });
    expect(labels(c)).toEqual([
      "Published Tue 16 Jun 2026, 9:00 AM",
      "Goes out next: X Post, Thu 18 Jun 2026, 9:00 AM",
    ]);
    // A failed post with a new time waits again; without one it failed.
    expect(postChipLabel(again, c, NOW)).toBe("X Post, Scheduled");
    expect(postChipStatus({ ...again, scheduled_at: null }, c, NOW)).toBe("failed");
  });

  it("reads Failed, not Approved, when only the Campaign knows that the post failed", () => {
    const x = waitingPost(null) as CampaignListPost;
    const waits = { ...waitingPost(at(18)), platform: "linkedin" } as CampaignListPost;
    const c = row({ scheduled_at: at(18), posts: [x, waits], failed_platforms: ["x"] });
    expect(postChipStatus(x, c, NOW)).toBe("failed");
    expect(postChipStatus(waits, c, NOW)).toBe("scheduled");
    // It got a new time since.
    expect(postChipStatus({ ...x, scheduled_at: at(18) }, c, NOW)).toBe("scheduled");
  });

  it("falls back to when it was created, and names no time on a rejected Campaign", () => {
    expect(labels(row({ status: "rejected", scheduled_at: at(18), article_scheduled_at: at(18) }))).toEqual(["Created 1 Jun"]);
    expect(labels(row({ created_at: "soon" }))).toEqual([]);
  });

  it("gives the time element a full time from a naive server time", () => {
    const [time] = rowTimes(row({ article_scheduled_at: "2026-06-18T09:00:00" }), NOW);
    expect(time.iso).toBe("2026-06-18T09:00:00.000Z");
  });
});

describe("posts with an unknown result", () => {
  const chip = (platform: string, status: "pending" | "published" | "failed" = "failed") =>
    ({ ...waitingPost(null), platform, status }) as CampaignListPost;

  it("reads May be live where the stored status says failed", () => {
    const c = row({ status: "partially_published", published_platforms: ["x"], unknown_result_platforms: ["linkedin"] });
    expect(postChipLabel(chip("linkedin"), c, NOW)).toBe("LinkedIn Post, May be live");
    expect(postChipStatus(chip("x"), c, NOW)).toBe("published");
    expect(postChipStatus(chip("threads"), c, NOW)).toBe("failed");
    // Also in a scheduled Campaign: no run sends it again by itself.
    const planned = row({ scheduled_at: at(18), unknown_result_platforms: ["linkedin"] });
    expect(postChipStatus(chip("linkedin", "pending"), planned, NOW)).toBe("may_be_live");
  });

  it("says Scheduled for a post with a time ahead after others went out", () => {
    const c = row({ status: "partially_published", published_platforms: ["x"], failed_platforms: ["threads"] });
    expect(postChipStatus({ ...chip("linkedin", "pending"), scheduled_at: at(18) }, c, NOW)).toBe("scheduled");
    // A passed time or none: it did not go out.
    expect(postChipStatus({ ...chip("linkedin", "pending"), scheduled_at: at(16) }, c, NOW)).toBe("failed");
    expect(postChipStatus(chip("linkedin", "pending"), c, NOW)).toBe("failed");
  });

  it("reads Failed when an older server leaves the field out", () => {
    expect(postChipStatus(chip("linkedin"), row({ status: "failed" }), NOW)).toBe("failed");
  });

  it("shows a removed platform only when its post went out", () => {
    const posts = [chip("linkedin"), chip("x", "published"), chip("threads"), chip("instagram")];
    const c = row({
      posts,
      excluded_platforms: ["linkedin", "x", "threads"],
      published_platforms: ["threads"],
      unknown_result_platforms: ["linkedin"],
    });
    expect(shownPosts(c).map((p) => p.platform)).toEqual(["x", "threads", "instagram"]);
  });
});
