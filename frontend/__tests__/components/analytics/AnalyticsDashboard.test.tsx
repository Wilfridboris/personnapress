import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, screen, fireEvent, within } from "@testing-library/react";

vi.mock("@/hooks/usePostMetrics", () => ({
  useAnalyticsSummary: vi.fn(),
  usePostMetrics: vi.fn(),
}));

import { useAnalyticsSummary, usePostMetrics } from "@/hooks/usePostMetrics";
import { AnalyticsDashboard } from "@/app/(app)/analytics/AnalyticsDashboard";
import { fmt } from "@/lib/formatters";
import { useClientStore } from "@/lib/stores/useClientStore";
import type { ClientSummary, PostMetricItem } from "@/hooks/usePostMetrics";
import { HOUR, activeClient, ago, bestPost, noNumbers, post, query, summary } from "./fixtures";

const mockSummary = useAnalyticsSummary as ReturnType<typeof vi.fn>;
const mockPosts = usePostMetrics as ReturnType<typeof vi.fn>;

const list = (items: PostMetricItem[]) => ({ client_id: "client-a", items, freshest_captured_at: null, last_checked_at: null });

function show(items: PostMetricItem[] = [post()], totals: ClientSummary = summary()) {
  mockSummary.mockReturnValue(query.loaded(totals));
  mockPosts.mockReturnValue(query.loaded(list(items)));
  return render(<AnalyticsDashboard />);
}

const cards = () => screen.getByRole("region", { name: "All platforms" });
const posts = () => screen.getByRole("region", { name: "Posts" });

beforeEach(activeClient);
afterEach(() => vi.useRealTimers());

describe("the totals", () => {
  it("the best post comes first, then the numbers", () => {
    show([post()], summary({ best_post: bestPost() }));
    expect(cards()).toHaveTextContent(
      /Best post.*Total impressions12KTotal engagements450300 likes80 comments40 sharesEngagement rate3\.8%/,
    );
    expect(cards()).toHaveTextContent("Engagements divided by impressions, for posts that have both.");
    expect(screen.getAllByRole("row")).toHaveLength(2);
  });

  it("leaves out totals that no platform gave", () => {
    show([post()], summary({
      total_impressions: null, total_engagements: 0, total_likes: null, total_comments: 0, total_shares: null, engagement_rate: null,
    }));
    expect(cards()).toHaveTextContent("Total impressionsNo numbers yet");
    expect(cards()).toHaveTextContent("Total engagements00 comments");
    expect(cards()).toHaveTextContent("Engagement rateNo numbers yet");
    expect(cards()).not.toHaveTextContent(/N\/A|\u2014|like/);
  });

  it("says how many posts the impressions are from when some gave none", () => {
    const { unmount } = show([post()], summary({ posts_with_impressions: 8, posts_total: 12 }));
    expect(cards()).toHaveTextContent("Total impressions12KFrom 8 of 12 posts");
    unmount();
    show();
    expect(cards()).not.toHaveTextContent("From");
  });

  it("leaves out a total that is lower than its parts", () => {
    show([post()], summary({ total_engagements: 100 }));
    expect(cards()).toHaveTextContent("Total engagements300 likes80 comments40 shares");
  });

  it("no card has the hard shadow of something to press", () => {
    show();
    expect(cards().innerHTML).not.toContain("shadow");
  });
});

describe("the best post", () => {
  it("says its format, that it is a trial, and opens its Campaign", () => {
    show([post()], summary({ best_post: bestPost({ trial: "manual" }) }));
    expect(cards()).toHaveTextContent("Instagram Reel");
    expect(within(cards()).getByText("Trial")).toBeInTheDocument();
    expect(within(cards()).getByRole("link", { name: "Spring launch" })).toHaveAttribute("href", "/campaigns/c1");
    expect(within(cards()).getByRole("link", { name: /^View live on Instagram: Spring launch/ })).toHaveAttribute("href", "https://example.com/p/1");
  });

  it("an older API leaves fields out: the list has them", () => {
    const best = bestPost({ trial: undefined, published_at: undefined, campaign_id: undefined });
    show([post({ post_format: "reel", trial: "auto" })], summary({ best_post: best }));
    expect(within(cards()).getByText("Trial")).toBeInTheDocument();
    expect(within(cards()).getByText("Spring launch")).toBeInTheDocument();
  });

  it("a Story: a link while it is up, Ended after that, neither while its age is unknown", () => {
    const story = (published_at: string | null) =>
      show([post({ published_post_id: "other" })], summary({ best_post: bestPost({ post_format: "story", published_at }) }));
    const live = story(ago(2 * HOUR));
    expect(within(cards()).getByRole("link", { name: /View live/ })).toBeInTheDocument();
    live.unmount();
    const over = story(ago(30 * HOUR));
    expect(cards()).toHaveTextContent("Ended");
    expect(within(cards()).queryByRole("link", { name: /View live/ })).toBeNull();
    over.unmount();
    story(null);
    expect(cards()).not.toHaveTextContent("Ended");
    expect(within(cards()).queryByRole("link", { name: /View live/ })).toBeNull();
  });

  it.each([null, bestPost({ engagements: 0 }), bestPost({ engagements: null })])("none without engagements", (best_post) => {
    show([post()], summary({ best_post }));
    expect(cards()).toHaveTextContent("Best postNo engagements yet");
  });
});

describe("when the numbers are from", () => {
  it.each([
    [ago(HOUR), ago(HOUR), "Newest numbers from 1 hour ago."],
    [ago(50 * HOUR), ago(HOUR / 6), "Newest numbers from 2 days ago. Last checked 10 minutes ago."],
    [null, ago(HOUR / 60), "Last checked 1 minute ago."],
    [ago(0), ago(0), "Newest numbers from just now."],
  ])("%s, %s", (freshest_captured_at, last_checked_at, text) => {
    show([post()], summary({ freshest_captured_at, last_checked_at }));
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("reads a time without a zone as UTC", () => {
    const naive = ago(HOUR).replace("Z", "");
    show([post()], summary({ freshest_captured_at: naive, last_checked_at: naive }));
    expect(screen.getByText("Newest numbers from 1 hour ago.")).toBeInTheDocument();
  });

  it("moves on by itself on an open page, and so does Ended", () => {
    vi.useFakeTimers({ now: Date.parse("2026-12-28T12:00:00Z") });
    show(
      [post({ post_format: "story", published_at: "2026-12-27T12:01:30Z" })],
      summary({ freshest_captured_at: "2026-12-28T12:00:00Z", last_checked_at: "2026-12-28T12:00:00Z" }),
    );
    expect(screen.getByText("Newest numbers from just now.")).toBeInTheDocument();
    expect(posts()).not.toHaveTextContent("Ended");
    act(() => void vi.advanceTimersByTime(120_000));
    expect(screen.getByText("Newest numbers from 2 minutes ago.")).toBeInTheDocument();
    expect(posts()).toHaveTextContent("Ended");
  });
});

describe("connections that need attention", () => {
  it("one alert for each platform, above the totals; the rows stay calm", () => {
    show([
      post({ platform: "threads", unavailable_reason: "token_expired" }),
      post({ published_post_id: "p2", platform: "threads", unavailable_reason: "token_expired" }),
    ]);
    const again = screen.getAllByText("Already reconnected? New numbers come within about an hour.");
    expect(again).toHaveLength(1);
    expect(screen.getByText("The Threads connection has expired. New numbers stop until you reconnect.")).toBeInTheDocument();
    expect(again[0].compareDocumentPosition(cards()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(document.querySelectorAll(".lucide-triangle-alert")).toHaveLength(1);
    const links = screen.getAllByRole("link", { name: "Reconnect Threads" });
    expect(links).toHaveLength(3);
    links.forEach((link) => expect(link).toHaveAttribute("href", "/clients/client-a/connections"));
  });
});

describe("loading, empty and failed", () => {
  it("one loading line while both load, also without a connection", () => {
    mockSummary.mockReturnValue({ ...query.pending(), isLoading: false, fetchStatus: "paused" });
    mockPosts.mockReturnValue({ ...query.pending(), isLoading: false, fetchStatus: "paused" });
    render(<AnalyticsDashboard />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading Analytics");
    expect(document.body).not.toHaveTextContent("No numbers yet");
  });

  it("shows the half that is there while the other one loads", () => {
    mockSummary.mockReturnValue(query.loaded(summary()));
    mockPosts.mockReturnValue(query.pending());
    render(<AnalyticsDashboard />);
    expect(cards()).toHaveTextContent("12K");
    expect(screen.getByText("Loading Analytics")).toBeInTheDocument();
  });

  it("no posts: a text that fits all platforms, X and YouTube included", () => {
    show([], summary({ posts_tracked: 0 }));
    expect(screen.getByRole("heading", { name: "No numbers yet." })).toBeInTheDocument();
    expect(
      screen.getByText("Publish a post to Instagram, Facebook, Threads or LinkedIn, and its numbers appear here. PersonPress does not show numbers for X and YouTube posts yet."),
    ).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent("Meta");
  });

  it("a post that was not read yet is a row, not the empty state", () => {
    show(
      [post({ ...noNumbers, published_at: ago(HOUR / 2), last_checked_at: null, unavailable_reason: "no_snapshot" })],
      summary({
        posts_tracked: 0, posts_total: 0, posts_with_impressions: 0, total_impressions: null, total_engagements: null,
        total_likes: null, total_comments: null, total_shares: null, engagement_rate: null,
        freshest_captured_at: null, last_checked_at: null,
      }),
    );
    expect(screen.getByText(/has not been checked yet/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "No numbers yet." })).toBeNull();
    expect(document.body).not.toHaveTextContent(/Last checked|Newest numbers/);
  });

  it("checked, but never numbers", () => {
    show([post({ ...noNumbers, unavailable_reason: "token_expired" })], summary({ freshest_captured_at: null }));
    expect(screen.getByText("Last checked 1 hour ago.")).toBeInTheDocument();
  });

  it("no Client: the same words and way out as Content", () => {
    useClientStore.setState({ activeClientId: null, clients: [] });
    show();
    expect(screen.getByRole("heading", { name: "No client selected." })).toBeInTheDocument();
    expect(screen.getByText("Choose a client in the sidebar or create one.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
  });

  it("a saved Client that is gone is no Client", () => {
    useClientStore.setState({ activeClientId: "deleted" });
    show();
    expect(screen.getByRole("heading", { name: "No client selected." })).toBeInTheDocument();
    expect(mockPosts).toHaveBeenLastCalledWith(null);
  });

  it("waits for the Clients before it says that there is none", () => {
    useClientStore.setState({ activeClientId: null, isInitialized: false });
    show();
    expect(screen.getByRole("status")).toHaveTextContent("Loading Analytics");
  });

  it("the Clients did not load", () => {
    useClientStore.setState({ activeClientId: null, loadFailed: true });
    show();
    expect(screen.getByRole("alert")).toHaveTextContent("Analytics did not load. Refresh the page to try again.");
  });

  it("a failed load can be tried again", () => {
    const refetch = vi.fn();
    mockSummary.mockReturnValue(query.failed(refetch));
    mockPosts.mockReturnValue(query.failed(refetch));
    render(<AnalyticsDashboard />);
    expect(screen.getByRole("alert")).toHaveTextContent("The numbers could not be loaded.Check your connection, then try again.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledTimes(2);
  });

  it("only the totals fail: the posts stay, and only the totals are asked for again", () => {
    const refetch = vi.fn();
    const other = vi.fn();
    mockSummary.mockReturnValue(query.failed(refetch));
    mockPosts.mockReturnValue({ ...query.loaded(list([post()])), refetch: other });
    render(<AnalyticsDashboard />);
    expect(screen.getByRole("alert")).toHaveTextContent("The totals could not be loaded.");
    expect(posts()).toHaveTextContent("Spring launch");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledTimes(1);
    expect(other).not.toHaveBeenCalled();
  });

  it("only the posts fail: the totals stay", () => {
    mockSummary.mockReturnValue(query.loaded(summary()));
    mockPosts.mockReturnValue(query.failed());
    render(<AnalyticsDashboard />);
    expect(screen.getByRole("alert")).toHaveTextContent("The posts could not be loaded.");
    expect(cards()).toHaveTextContent("12K");
  });

  it.each(["totals", "posts"])("a failed refresh of the %s keeps the old numbers and says so", (which) => {
    const refetch = vi.fn();
    mockSummary.mockReturnValue(which === "totals" ? query.failed(refetch, summary()) : query.loaded(summary()));
    mockPosts.mockReturnValue(which === "posts" ? query.failed(refetch, list([post()])) : query.loaded(list([post()])));
    render(<AnalyticsDashboard />);
    expect(screen.getByRole("alert")).toHaveTextContent("The latest numbers did not load.");
    expect(cards()).toHaveTextContent("12K");
    expect(posts()).toHaveTextContent("Spring launch");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});

describe("the contract with the API", () => {
  const schema = readFileSync(resolve(__dirname, "../../../../backend/app/schemas/analytics.py"), "utf8")
    .replace(/\r\n/g, "\n")
    .replace(/"""[\s\S]*?"""/g, "");
  const fields = (name: string) =>
    [...schema.split(`class ${name}(BaseModel):`)[1].split(/\nclass /)[0].matchAll(/^ {4}(\w+): /gm)].map((match) => match[1]).sort();

  it.each([
    ["PostMetricItem", post()],
    ["BestPost", bestPost()],
    ["ClientSummaryResponse", summary()],
    ["ClientPostMetricsResponse", list([])],
  ])("%s: the page reads exactly the fields of the schema", (name, sample) => {
    expect(Object.keys(sample).sort()).toEqual(fields(name));
  });
});

describe("fmt", () => {
  it.each([[0, "0"], [999, "999"], [1_000, "1K"], [12_340, "12.3K"], [999_949, "999.9K"], [999_950, "1M"], [1_250_000, "1.3M"]])(
    "%s is %s", (n, text) => expect(fmt(n)).toBe(text));
});
