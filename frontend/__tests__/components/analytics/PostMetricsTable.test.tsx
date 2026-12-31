import { describe, it, expect, beforeEach } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { PostMetricsTable } from "@/components/analytics/PostMetricsTable";
import { averageWatch, isStoryOver, postKind } from "@/lib/postMetrics";
import type { PostMetricItem } from "@/hooks/usePostMetrics";
import { HOUR, activeClient, ago, noNumbers, post } from "./fixtures";

beforeEach(activeClient);

function table(...items: PostMetricItem[]) {
  render(
    <PostMetricsTable
      items={items.map((item, i) => ({ ...item, published_post_id: `p${i}` }))}
      now={Date.now()}
    />
  );
  return screen.getAllByRole("row").slice(1);
}

describe("PostMetricsTable rows", () => {
  it("a feed post, a Reel and a Story: three rows, each with its format and only its numbers", () => {
    const [feed, reel, story] = table(
      post(),
      post({ post_format: "reel", latest_avg_watch_ms: 4_210 }),
      post({
        post_format: "story", published_at: ago(3 * HOUR),
        latest_likes: null, latest_comments: 6, latest_shares: 2, latest_engagements: 9,
      })
    );
    expect(feed).toHaveTextContent("Instagram Post");
    expect(feed).toHaveTextContent("5K");
    expect(feed).toHaveTextContent("4.1K people reached");
    expect(feed).toHaveTextContent("150 likes30 comments20 shares");
    expect(feed).not.toHaveTextContent("average watch");

    expect(reel).toHaveTextContent("Instagram Reel");
    expect(reel).toHaveTextContent("4.2 s average watch time");

    expect(story).toHaveTextContent("Instagram Story");
    expect(story).toHaveTextContent("6 replies2 shares");
    expect(story).not.toHaveTextContent(/like|comment|average watch/);
    expect(within(story).getByRole("link", { name: /View live on Instagram: Spring launch/ })).toBeInTheDocument();
  });

  it("LinkedIn Document, and an unknown format shows the platform only", () => {
    const [document, unknown] = table(
      post({ platform: "linkedin", post_format: "document" }),
      post({ platform: "linkedin", post_format: "hologram", campaign_title: "Two" })
    );
    expect(document).toHaveTextContent("LinkedIn Document");
    expect(unknown).toHaveTextContent(/^LinkedInTwo/);
    expect(postKind("threads", null)).toBe("Threads");
    expect(postKind("threads", "constructor")).toBe("Threads");
  });

  it("Threads speaks of replies, and of reposts and shares together", () => {
    const [one, many] = table(
      post({ platform: "threads", latest_comments: 1, latest_shares: 1 }),
      post({ platform: "threads", latest_shares: 9 })
    );
    expect(one).toHaveTextContent("150 likes1 reply1 repost or share");
    expect(many).toHaveTextContent("9 reposts and shares");
  });

  it("shows likes of a Story when they are given", () => {
    const [row] = table(post({ post_format: "story", published_at: ago(HOUR), latest_likes: 7 }));
    expect(row).toHaveTextContent("7 likes30 replies20 shares");
  });

  it("the platform's icon stands beside the format", () => {
    const [row] = table(post({ platform: "linkedin", post_format: "video" }));
    expect(screen.getByText("LinkedIn Video").querySelector("svg")).not.toBeNull();
    expect(row.querySelector("svg")).not.toBeNull();
  });

  it("says when the post went out, and nothing when that is not known", () => {
    const [known, unknown] = table(
      post({ published_at: new Date(2026, 11, 18, 9, 0).toISOString() }), post({ published_at: null })
    );
    expect(known).toHaveTextContent("Published Fri 18 Dec 2026, 9:00 AM");
    expect(unknown).not.toHaveTextContent("Published");
  });

  it("the title opens the Campaign and heads the row", () => {
    const [row, old] = table(post(), post({ campaign_id: undefined, permalink: null }));
    expect(within(row).getByRole("link", { name: "Spring launch" })).toHaveAttribute("href", "/campaigns/c1");
    expect(within(row).getByRole("rowheader")).toHaveAttribute("abbr", "Spring launch");
    expect(within(row).getByRole("rowheader")).toHaveAttribute("scope", "row");
    expect(within(old).queryByRole("link")).toBeNull();
  });

  it("Trial Reel: a Trial tag next to the format", () => {
    const [trial, normal] = table(post({ post_format: "reel", trial: "manual" }), post({ post_format: "reel" }));
    expect(within(trial).getByText("Trial")).toBeInTheDocument();
    expect(within(normal).queryByText("Trial")).toBeNull();
  });

  it("a Story that is over says Ended, has no live link and keeps its numbers", () => {
    const [row] = table(post({ post_format: "story", published_at: ago(25 * HOUR), latest_impressions: 77 }));
    expect(row).toHaveTextContent("Ended");
    expect(within(row).queryByRole("link", { name: /View live/ })).toBeNull();
    expect(row).toHaveTextContent("77");
  });

  it("a Story that is over without numbers says why", () => {
    const [row] = table(
      post({ ...noNumbers, post_format: "story", published_at: ago(25 * HOUR), unavailable_reason: "story_ended" })
    );
    expect(row).toHaveTextContent("This Story ended before its numbers were ready.");
    expect(row).toHaveTextContent("Ended");
  });

  it("never shows a missing number as 0, N/A or a dash, and shows a real 0", () => {
    const [none, zero] = table(
      post({ ...noNumbers, unavailable_reason: "no_snapshot", published_at: null }),
      post({ latest_impressions: 0, latest_engagements: 0, latest_likes: 0, latest_comments: null, latest_shares: null })
    );
    expect(none).not.toHaveTextContent(/N\/A|\u2014/);
    const cells = within(none).getAllByRole("cell").map((cell) => cell.textContent);
    expect(cells.slice(0, 3)).toEqual(["Not given", "Not given", "No trend yet"]);
    expect(zero).toHaveTextContent("0 likes");
    expect(zero).not.toHaveTextContent("comment");
  });

  it("a Facebook Reel with likes and no impressions: its place stays, and the row says why", () => {
    const [row] = table(
      post({
        platform: "facebook_page", post_format: "reel", unavailable_reason: "reel_stats_unsupported",
        latest_impressions: null, latest_reach: null, latest_engagements: 12, latest_likes: 12,
        latest_comments: null, latest_shares: null, engagement_rate: null,
      })
    );
    const [impressions, engagements] = within(row).getAllByRole("cell");
    expect(impressions).toHaveTextContent(/^Not given$/);
    expect(impressions).not.toHaveClass("max-xl:sr-only");
    expect(engagements).toHaveTextContent("1212 likes");
    expect(row).toHaveTextContent("Facebook does not give PersonPress the impressions of this Reel.");
  });

  it("a post with only its reach says that the impressions are not given", () => {
    const [row] = table(post({ ...noNumbers, latest_reach: 70 }));
    const cells = within(row).getAllByRole("cell");
    expect(cells[0]).toHaveTextContent(/^ImpressionsNot given70 people reached$/);
    // Seen by everybody, not only by a screen reader.
    expect(within(cells[0]).getByText("Not given")).not.toHaveClass("sr-only");
  });

  it("leaves out engagements that are lower than their parts", () => {
    const [row] = table(post({ latest_engagements: 100 }));
    expect(within(row).getAllByRole("cell")[1]).toHaveTextContent(/^Engagements150 likes30 comments20 shares$/);
  });

  it("below the table width each number has its column name in its cell", () => {
    const [row] = table(post());
    const cells = within(row).getAllByRole("cell");
    ["Impressions", "Engagements", "Trend"].forEach((name, i) => {
      const label = within(cells[i]).getByText(name);
      expect(label).toHaveClass("xl:hidden");
      expect(label).toHaveAttribute("aria-hidden", "true");
    });
  });

  it("no cell is taken out of the accessibility tree", () => {
    const rows = table(post(), post({ ...noNumbers, permalink: null }), post({ latest_impressions: null, latest_reach: null }));
    for (const row of rows) {
      expect(within(row).getAllByRole("cell")).toHaveLength(4);
      for (const cell of row.children) expect(cell.className).not.toMatch(/(^|[\s:])hidden/);
    }
  });

  it("numbers and a reason: both are shown", () => {
    const [row] = table(
      post({ platform: "linkedin", unavailable_reason: "token_expired", captured_at: ago(72 * HOUR), last_checked_at: ago(HOUR) })
    );
    expect(row).toHaveTextContent("5K");
    expect(row).toHaveTextContent("The LinkedIn connection has expired. The numbers here are from");
    expect(within(row).getByRole("link", { name: "Reconnect LinkedIn" })).toBeInTheDocument();
  });

  it("the trend skips readings that did not give the engagements", () => {
    const reading = (engagements: number | null) => ({ captured_at: ago(HOUR), impressions: 1, engagements });
    const [gap, single] = table(
      post({ series: [reading(100), reading(null), reading(200)] }),
      post({ series: [reading(null), reading(200)] })
    );
    expect(gap).toHaveTextContent("Engagement trend: up, now 200");
    expect(gap.querySelector("polyline")!.getAttribute("points")!.split(" ")).toHaveLength(2);
    expect(single).toHaveTextContent("No trend yet");
  });

  it("the trend starts at a real 0, and has no title and no red", () => {
    const reading = (engagements: number) => ({ captured_at: ago(HOUR), impressions: 1, engagements });
    const [up, down] = table(post({ series: [reading(0), reading(5)] }), post({ series: [reading(5), reading(0)] }));
    expect(up).toHaveTextContent("Engagement trend: up, now 5");
    expect(down).toHaveTextContent("Engagement trend: down, now 0");
    expect(down.querySelector("polyline")).toHaveClass("text-ink");
    expect(down.querySelector("[title]")).toBeNull();
  });

  it("the trend says last known when the last reading has no value", () => {
    const reading = (engagements: number | null) => ({ captured_at: ago(HOUR), impressions: 1, engagements });
    const [gap, expired] = table(
      post({ series: [reading(100), reading(200), reading(null)] }),
      post({ unavailable_reason: "token_expired", captured_at: ago(72 * HOUR) })
    );
    expect(gap).toHaveTextContent("Engagement trend: up, last known 200");
    expect(expired).toHaveTextContent("last known 200");
  });

  it("only links to web addresses", () => {
    const [row] = table(post({ permalink: "javascript:alert(1)" }));
    expect(within(row).queryByRole("link", { name: /View live/ })).toBeNull();
  });

  it("says under the list where the X and YouTube posts are and when posts are checked", () => {
    table(post());
    const x = "X and YouTube posts are not in this list. PersonPress does not show their numbers yet.";
    expect(screen.getByText(x)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Instagram" }));
    expect(screen.queryByText(x)).toBeNull();
    expect(screen.getByText(
      "New posts are checked every hour on the first day, every day in the first week, then once a week for 90 days. Engagements can also include saves, clicks and quotes."
    )).toBeInTheDocument();
  });

  it("the filter keeps one platform and says how many posts are left", () => {
    table(post(), post(), post({ platform: "facebook_page", campaign_title: "Facebook Campaign" }));
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    fireEvent.click(screen.getByRole("button", { name: "Facebook" }));
    expect(screen.queryByText("Spring launch")).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent(/^1 post$/);
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByRole("status")).toHaveTextContent(/^3 posts$/);
  });

  it("the table keeps its roles and headers", () => {
    table(post());
    expect(screen.getByRole("table", { name: "Posts" })).toBeInTheDocument();
    const headers = screen.getAllByRole("columnheader");
    expect(headers.map((th) => th.textContent)).toEqual(["Post", "Impressions", "Engagements", "Trend", "Link"]);
    headers.forEach((th) => expect(th).toHaveAttribute("scope", "col"));
  });
});

describe("words for one number", () => {
  it.each([
    [null, null],
    [0, "0 s average watch time"],
    [4_210, "4.2 s average watch time"],
    [12_000, "12 s average watch time"],
    [59_970, "1 min average watch time"],
    [72_400, "1 min 12 s average watch time"],
  ])("average watch of %s ms", (ms, text) => {
    expect(averageWatch(ms)).toBe(text);
  });

  it("a Story is over 24 hours after its publish, other formats never", () => {
    const now = Date.parse("2026-12-28T12:00:00Z");
    const story = (published_at: string | null) => isStoryOver({ post_format: "story", published_at }, now);
    expect(story("2026-12-27T12:00:01Z")).toBe(false);
    expect(story("2026-12-27T12:00:00Z")).toBe(true);
    expect(story(null)).toBe(false);
    expect(isStoryOver({ post_format: "reel", published_at: "2026-01-01T00:00:00Z" }, now)).toBe(false);
  });
});

describe("PostMetricsTable empty filter", () => {
  it("shows an inline empty line with Clear filters that resets to all", () => {
    render(<PostMetricsTable items={[post({ platform: "linkedin" })]} now={Date.now()} />);
    fireEvent.click(screen.getByRole("button", { name: "Instagram" }));

    expect(screen.getByText("No posts match this filter.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /No posts/ })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.queryByText("No posts match this filter.")).toBeNull();
    const all = screen.getByRole("button", { name: "All" });
    expect(all).toHaveAttribute("aria-pressed", "true");
    expect(all).toHaveFocus();
    expect(screen.getByText("Spring launch")).toBeInTheDocument();
  });

  it("offers no Clear filters when nothing is filtered", () => {
    render(<PostMetricsTable items={[]} now={Date.now()} />);
    expect(screen.getByText("No posts to show yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
  });
});
