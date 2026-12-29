import { describe, it, expect, vi, beforeAll, afterAll, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, within, act } from "@testing-library/react";
import type { ArticleListItem, CampaignListItem, CampaignListPost } from "@/lib/types";

// Pin system time to July 2026 so the calendar always initialises to that month.
beforeAll(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-07-01T12:00:00Z"));
});
afterAll(() => {
  vi.useRealTimers();
});

// next/navigation: the search params live in a tiny store so router.replace
// re-renders the calendar like a real URL change.
const nav = vi.hoisted(() => {
  let query = "";
  const listeners = new Set<() => void>();
  return {
    get: () => query,
    set(next: string) {
      query = next;
      listeners.forEach((l) => l());
    },
    subscribe(l: () => void) {
      listeners.add(l);
      return () => listeners.delete(l);
    },
  };
});
const mockReplace = vi.fn((url: string) => {
  const i = url.indexOf("?");
  nav.set(i >= 0 ? url.slice(i + 1) : "");
});
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    useRouter: () => ({ push: vi.fn(), replace: mockReplace }),
    usePathname: () => "/calendar",
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(nav.subscribe, nav.get, nav.get)),
  };
});

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: { activeClientId: string | null }) => unknown) =>
    selector({ activeClientId: "client-abc" }),
}));

vi.mock("@/hooks/useCalendarCampaigns", () => ({
  useCalendarCampaigns: vi.fn(),
  useCalendarArticles: vi.fn(),
  useReviewCampaigns: vi.fn(),
}));
vi.mock("@/hooks/usePlatformConnections", () => ({
  usePlatformConnections: vi.fn(),
}));

// PlatformIcon as a queryable marker.
vi.mock("@/components/ui/PlatformIcon", () => ({
  PlatformIcon: ({ platform }: { platform: string }) => (
    <span data-testid="platform-icon" data-platform={platform} />
  ),
}));

const { useCalendarArticles, useCalendarCampaigns, useReviewCampaigns } = await import("@/hooks/useCalendarCampaigns");
const { usePlatformConnections } = await import("@/hooks/usePlatformConnections");

import { ContentCalendar } from "@/components/calendar/ContentCalendar";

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

function makeCampaign(overrides: Partial<CampaignListItem> = {}): CampaignListItem {
  return {
    id: "camp-1",
    client_id: "client-abc",
    generation_job_status: null,
    brain_dump: "test",
    blog_html: "<h1>Spring launch</h1><p>Body</p>",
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
    created_at: "2026-07-01T10:00:00Z",
    // Edited Friday: the Calendar must not use this.
    updated_at: "2026-07-17T10:00:00Z",
    title: "Spring launch",
    source: "notes",
    published_at: "2026-07-14T09:02:00",
    posts: [post()],
    thumbnail: null,
    ...overrides,
  };
}

type MockOpts = { isLoading?: boolean; isError?: boolean; truncated?: boolean; failureCount?: number };
const calendarRefetch = vi.fn();
const reviewRefetch = vi.fn();

function result(data: CampaignListItem[] | undefined, opts: MockOpts, refetch: () => void) {
  return {
    data: data ? { items: data, truncated: opts.truncated ?? false } : undefined,
    isLoading: opts.isLoading ?? false,
    isError: opts.isError ?? false,
    refetch,
  };
}

function mockCalendarData(data: CampaignListItem[] | undefined, opts: MockOpts = {}) {
  vi.mocked(useCalendarCampaigns).mockReturnValue(
    result(data, opts, calendarRefetch) as unknown as ReturnType<typeof useCalendarCampaigns>,
  );
}

function mockReviewData(data: CampaignListItem[] | undefined, opts: MockOpts = {}) {
  vi.mocked(useReviewCampaigns).mockReturnValue(
    result(data, opts, reviewRefetch) as unknown as ReturnType<typeof useReviewCampaigns>,
  );
}

const articlesRefetch = vi.fn();
function mockArticles(data: ArticleListItem[] | undefined, opts: MockOpts = {}) {
  vi.mocked(useCalendarArticles).mockReturnValue({
    data: data ? { items: data, truncated: opts.truncated ?? false } : undefined,
    isLoading: opts.isLoading ?? false,
    isError: opts.isError ?? false,
    failureCount: opts.failureCount ?? (opts.isError ? 1 : 0),
    refetch: articlesRefetch,
  } as unknown as ReturnType<typeof useCalendarArticles>);
}

function makeArticle(overrides: Partial<ArticleListItem> = {}): ArticleListItem {
  return {
    id: "a1",
    slug: "field-notes",
    title: "Field notes",
    status: "hidden",
    published_at: "2026-07-01T10:00:00",
    updated_at: "2026-07-01T10:00:00",
    scheduled_at: "2026-07-21T09:00:00",
    first_published_at: null,
    origin: "app",
    campaign_id: null,
    featured_image_url: null,
    featured_image_alt: null,
    live_url: null,
    ...overrides,
  };
}

function mockConnections(platforms: string[]) {
  vi.mocked(usePlatformConnections).mockReturnValue({
    data: { items: platforms.map((platform) => ({ platform, connected: true })) },
  } as unknown as ReturnType<typeof usePlatformConnections>);
}

beforeEach(() => {
  vi.clearAllMocks();
  nav.set("");
  mockReviewData([]);
  mockArticles([]);
  mockConnections([]);
});

describe("ContentCalendar", () => {
  it("renders the current month header in an H2", () => {
    mockCalendarData([]);
    render(<ContentCalendar />);
    expect(screen.getAllByRole("heading", { level: 2 })[0]).toHaveTextContent("July 2026");
  });

  it("fetches the viewed month for the active Client", () => {
    mockCalendarData([]);
    render(<ContentCalendar />);
    expect(vi.mocked(useCalendarCampaigns)).toHaveBeenCalledWith("client-abc", 2026, 6);
    expect(vi.mocked(useReviewCampaigns)).toHaveBeenCalledWith("client-abc");
  });

  it("places a published post at its published_at, not updated_at", () => {
    mockCalendarData([makeCampaign()]);
    render(<ContentCalendar />);

    const cell = screen.getByRole("gridcell", { name: "July 14, 2026, 1 post" });
    const entry = within(cell).getByRole("link", {
      name: /^Spring launch, Instagram Reel, published \d{1,2}:\d{2} (AM|PM)$/,
    });
    expect(entry).toHaveAttribute("href", "/campaigns/camp-1");
    expect(entry).toHaveTextContent("Instagram Reel");
    expect(within(entry).getByTestId("platform-icon")).toHaveAttribute("data-platform", "instagram");
    expect(screen.getByRole("gridcell", { name: "July 17, 2026, nothing" })).toBeInTheDocument();
  });

  it("shows one entry per post, scheduled posts at their scheduled_at", () => {
    mockCalendarData([
      makeCampaign({
        status: "partially_published",
        posts: [
          post({ platform: "instagram", post_format: "reel", published_at: "2026-07-14T09:02:00" }),
          post({ platform: "x", post_format: "feed", status: "failed", published_at: null }),
          post({
            platform: "linkedin",
            post_format: "feed",
            status: "pending",
            published_at: null,
            scheduled_at: "2026-07-20T09:00:00",
          }),
        ],
      }),
    ]);
    render(<ContentCalendar />);

    expect(screen.getByRole("gridcell", { name: "July 14, 2026, 1 post" })).toBeInTheDocument();
    const cell = screen.getByRole("gridcell", { name: "July 20, 2026, 1 post" });
    expect(
      within(cell).getByRole("link", { name: /^Spring launch, LinkedIn Post, scheduled \d{1,2}:\d{2} (AM|PM)$/ }),
    ).toBeInTheDocument();
    // The failed X post has no time and is not placed.
    expect(screen.queryByRole("link", { name: /X Post/ })).not.toBeInTheDocument();
  });

  it("counts every post on a day in the cell label", () => {
    mockCalendarData([
      makeCampaign({
        posts: [
          post({ platform: "instagram", published_at: "2026-07-17T09:00:00" }),
          post({ platform: "x", post_format: "feed", published_at: "2026-07-17T10:00:00" }),
        ],
      }),
    ]);
    render(<ContentCalendar />);
    expect(screen.getByRole("gridcell", { name: "July 17, 2026, 2 posts" })).toBeInTheDocument();
  });

  it("gives a blog-only Campaign one Blog entry", () => {
    mockCalendarData([makeCampaign({ posts: [], published_at: "2026-07-09T15:00:00" })]);
    render(<ContentCalendar />);
    const cell = screen.getByRole("gridcell", { name: "July 9, 2026, 1 article" });
    expect(within(cell).getByRole("link", { name: /^Spring launch, Blog, published/ })).toHaveTextContent("Blog");
  });

  it("shows an article written directly in Blog on its day, linking to the article", () => {
    mockCalendarData([]);
    mockArticles([
      makeArticle(),
      makeArticle({ id: "a2", title: "Out already", status: "published", scheduled_at: null, published_at: "2026-07-08T09:00:00" }),
    ]);
    render(<ContentCalendar />);
    expect(vi.mocked(useCalendarArticles)).toHaveBeenCalledWith("client-abc", 2026, 6);
    const cell = screen.getByRole("gridcell", { name: "July 21, 2026, 1 article" });
    expect(within(cell).getByRole("link", { name: /^Field notes, Blog, scheduled/ })).toHaveAttribute("href", "/articles/a1");
    expect(screen.getByRole("link", { name: /^Out already, Blog, published/ })).toHaveAttribute("href", "/articles/a2");
  });

  it("holds an article whose Campaign needs review", () => {
    mockCalendarData([]);
    mockArticles([makeArticle({ origin: "campaign", campaign_id: "c9", campaign_status: "pending_approval" })]);
    render(<ContentCalendar />);
    expect(screen.getByRole("link", { name: /^Field notes, Blog, scheduled .*, needs review$/ })).toHaveAttribute(
      "data-held",
      "true",
    );
  });

  it("keeps the Campaign entries and says so when the articles did not load", () => {
    mockCalendarData([makeCampaign()]);
    mockArticles(undefined, { isError: true });
    render(<ContentCalendar />);
    expect(screen.getByRole("link", { name: /^Spring launch, Instagram Reel/ })).toBeInTheDocument();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Your articles did not load, so some may be missing here.");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(articlesRefetch).toHaveBeenCalledTimes(1);
  });

  it("renders every post of a big month (no 100 cap)", () => {
    const campaigns = Array.from({ length: 130 }, (_, i) =>
      makeCampaign({
        id: `c${i}`,
        title: `Campaign ${i}`,
        posts: [post({ published_at: `2026-07-${String((i % 28) + 1).padStart(2, "0")}T12:00:00` })],
      }),
    );
    mockCalendarData(campaigns);
    render(<ContentCalendar />);
    // Every post counts in its day; cells show 3 and "{n} more" holds the rest.
    const total = screen
      .getAllByRole("gridcell")
      .map((c) => Number(/, (\d+) posts?$/.exec(c.getAttribute("aria-label") ?? "")?.[1] ?? 0))
      .reduce((sum, n) => sum + n, 0);
    expect(total).toBe(130);
    for (const more of screen.getAllByRole("button", { name: /^\d+ more on July/ })) fireEvent.click(more);
    expect(screen.getAllByRole("link", { name: /Instagram Reel, published/ })).toHaveLength(130);
  }, 20_000);

  it("shows a held Campaign faint on its day with a Needs review badge", () => {
    mockCalendarData([
      makeCampaign({
        status: "pending_approval",
        scheduled_at: "2026-07-22T09:00:00",
        published_at: null,
        posts: [post({ status: "pending", published_at: null, scheduled_at: "2026-07-22T09:00:00" })],
      }),
    ]);
    render(<ContentCalendar />);
    const cell = screen.getByRole("gridcell", { name: "July 22, 2026, 1 post" });
    const entry = within(cell).getByRole("link", { name: /scheduled .*, needs review$/ });
    expect(entry).toHaveAttribute("data-held", "true");
    expect(entry.className).toContain("bg-paper");
    expect(within(entry).getByText("Needs review")).toBeInTheDocument();
  });

  it("does not let an entry be dragged", () => {
    mockCalendarData([makeCampaign()]);
    render(<ContentCalendar />);
    const entry = screen.getByRole("link", { name: /Spring launch, Instagram Reel/ });
    expect(entry).toHaveAttribute("draggable", "false");
    const event = new Event("dragstart", { bubbles: true, cancelable: true });
    const spy = vi.spyOn(event, "preventDefault");
    entry.dispatchEvent(event);
    expect(spy).toHaveBeenCalled();
  });

  it("shows the kit empty state when nothing falls in the month", () => {
    mockCalendarData([makeCampaign({ posts: [post({ published_at: "2026-06-15T10:00:00" })] })]);
    render(<ContentCalendar />);

    const empty = screen.getByRole("heading", { level: 3, name: "Nothing went out or is scheduled this month." });
    const month = screen.getAllByRole("heading", { level: 2 })[0];
    expect(month.compareDocumentPosition(empty) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText("Posts and articles appear here on the day they go out.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Content" })).toHaveAttribute("href", "/campaigns");
  });

  it("reads the month from the URL", () => {
    nav.set("month=2026-03");
    mockCalendarData([]);
    render(<ContentCalendar />);
    expect(screen.getAllByRole("heading", { level: 2 })[0]).toHaveTextContent("March 2026");
    expect(vi.mocked(useCalendarCampaigns)).toHaveBeenCalledWith("client-abc", 2026, 2);
  });

  it("previous and next month update the URL and keep the platform", () => {
    nav.set("platform=x");
    mockCalendarData([]);
    render(<ContentCalendar />);

    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Previous month" }));
    });
    expect(mockReplace).toHaveBeenLastCalledWith("/calendar?platform=x&month=2026-06", { scroll: false });
    expect(screen.getAllByRole("heading", { level: 2 })[0]).toHaveTextContent("June 2026");

    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Next month" }));
    });
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Next month" }));
    });
    expect(mockReplace).toHaveBeenLastCalledWith("/calendar?platform=x&month=2026-08", { scroll: false });
    expect(screen.getAllByRole("heading", { level: 2 })[0]).toHaveTextContent("August 2026");
  });

  it("wraps the year between December and January", () => {
    nav.set("month=2026-12");
    mockCalendarData([]);
    render(<ContentCalendar />);
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Next month" }));
    });
    expect(mockReplace).toHaveBeenLastCalledWith("/calendar?month=2027-01", { scroll: false });
  });

  it("filters entries and the review list by platform, kept in the URL", () => {
    mockConnections(["instagram", "x", "wordpress"]);
    mockCalendarData([
      makeCampaign({
        posts: [
          post({ platform: "instagram", published_at: "2026-07-14T09:00:00" }),
          post({ platform: "x", post_format: "feed", published_at: "2026-07-15T09:00:00" }),
        ],
      }),
    ]);
    mockReviewData([
      makeCampaign({ id: "r1", title: "Insta only", status: "pending_approval", posts: [post({ status: "pending" })] }),
      makeCampaign({
        id: "r2",
        title: "X only",
        status: "pending_approval",
        posts: [post({ platform: "x", post_format: "feed", status: "pending" })],
      }),
    ]);
    render(<ContentCalendar />);

    const group = screen.getByRole("radiogroup", { name: "Platform" });
    const options = within(group).getAllByRole("radio").map((r) => r.textContent);
    // All plus connected platforms a post can go to (no WordPress).
    expect(options).toEqual(["All", "X", "Instagram"]);

    act(() => {
      fireEvent.click(within(group).getByRole("radio", { name: "X" }));
    });
    expect(mockReplace).toHaveBeenLastCalledWith("/calendar?platform=x", { scroll: false });
    expect(screen.queryByRole("link", { name: /Instagram Reel/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /X Post, published/ })).toBeInTheDocument();
    const review = screen.getByRole("region", { name: "Needs your attention" });
    expect(within(review).queryByRole("link", { name: "Insta only" })).not.toBeInTheDocument();
    expect(within(review).getByRole("link", { name: "X only" })).toBeInTheDocument();

    act(() => {
      fireEvent.click(within(screen.getByRole("radiogroup", { name: "Platform" })).getByRole("radio", { name: "All" }));
    });
    expect(mockReplace).toHaveBeenLastCalledWith("/calendar", { scroll: false });
    expect(screen.getByRole("link", { name: /Instagram Reel/ })).toBeInTheDocument();
  });

  it("hides the platform filter when nothing is connected", () => {
    mockCalendarData([]);
    render(<ContentCalendar />);
    expect(screen.queryByRole("radiogroup", { name: "Platform" })).not.toBeInTheDocument();
  });

  it("shows a skeleton while loading", () => {
    mockCalendarData(undefined, { isLoading: true });
    render(<ContentCalendar />);
    expect(screen.queryByRole("grid")).not.toBeInTheDocument();
    expect(screen.getByText("Loading Calendar")).toBeInTheDocument();
    expect(screen.queryByText("Nothing went out or is scheduled this month.")).not.toBeInTheDocument();
  });

  it("does not hold back the Campaigns while the articles are asked for again", () => {
    mockCalendarData([makeCampaign()]);
    mockArticles(undefined, { isLoading: true, failureCount: 1 });
    render(<ContentCalendar />);
    expect(screen.getByRole("link", { name: /^Spring launch, Instagram Reel/ })).toBeInTheDocument();
  });

  it("shows an error alert with Try again on API failure", () => {
    mockCalendarData(undefined, { isError: true });
    render(<ContentCalendar />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("The calendar did not load.");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(calendarRefetch).toHaveBeenCalled();
  });

  it.each([
    ["posts", true, false],
    ["articles", false, true],
  ])("says when some %s could not be shown", (_what, campaignsCut, articlesCut) => {
    mockCalendarData([makeCampaign()], { truncated: campaignsCut });
    mockArticles([], { truncated: articlesCut });
    render(<ContentCalendar />);
    expect(screen.getByText(/^Some posts or articles could not be shown\./)).toBeInTheDocument();
  });

  it("does not warn when everything loaded", () => {
    mockCalendarData([makeCampaign()]);
    render(<ContentCalendar />);
    expect(screen.queryByText(/could not be shown/)).not.toBeInTheDocument();
  });

  it("falls back to the current month for a year before 1970", () => {
    nav.set("month=1969-05");
    mockCalendarData([]);
    render(<ContentCalendar />);
    expect(screen.getAllByRole("heading", { level: 2 })[0]).toHaveTextContent("July 2026");
  });

  it("explains a month emptied by the platform filter and clears it", () => {
    nav.set("platform=x");
    mockConnections(["x", "instagram"]);
    mockCalendarData([makeCampaign()]);
    render(<ContentCalendar />);

    expect(screen.queryByText("Nothing went out or is scheduled this month.")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 3, name: "No X posts this month." })).toBeInTheDocument();
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Show all platforms" }));
    });
    expect(mockReplace).toHaveBeenLastCalledWith("/calendar", { scroll: false });
    expect(screen.getByRole("link", { name: /Instagram Reel/ })).toBeInTheDocument();
  });

  it("keeps the kit copy for a truly empty month under a filter", () => {
    nav.set("platform=x");
    mockCalendarData([]);
    render(<ContentCalendar />);
    expect(screen.getByText("Nothing went out or is scheduled this month.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show all platforms" })).not.toBeInTheDocument();
  });

  it("shows at most 3 entries in a day cell and expands the rest in place", () => {
    mockCalendarData([
      makeCampaign({
        posts: ["instagram", "x", "linkedin", "threads", "facebook_page"].map((platform, i) =>
          post({ platform, post_format: "feed", published_at: `2026-07-14T1${i + 1}:00:00` }),
        ),
      }),
    ]);
    render(<ContentCalendar />);

    const cell = screen.getByRole("gridcell", { name: "July 14, 2026, 5 posts" });
    expect(within(cell).getAllByRole("link")).toHaveLength(3);
    const more = within(cell).getByRole("button", { name: "2 more on July 14, 2026" });
    expect(more).toHaveTextContent("2 more");
    expect(more).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(more);
    expect(within(cell).getAllByRole("link")).toHaveLength(5);
    const fewer = within(cell).getByRole("button", { name: "Show fewer on July 14, 2026" });
    expect(fewer).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(fewer);
    expect(within(cell).getAllByRole("link")).toHaveLength(3);
  });
});

describe("Needs your attention", () => {
  it("lists every Campaign in Needs review or Partly published with its badge and link", () => {
    mockCalendarData([]);
    mockReviewData([
      makeCampaign({ id: "a", title: "First", status: "pending_approval", posts: [post({ status: "pending" })] }),
      makeCampaign({ id: "b", title: "Second", status: "pending_approval", posts: [] }),
      makeCampaign({ id: "c", title: "Third", status: "partially_published" }),
    ]);
    render(<ContentCalendar />);

    const review = screen.getByRole("region", { name: "Needs your attention" });
    const items = within(review).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(within(review).getByRole("link", { name: "First" })).toHaveAttribute("href", "/campaigns/a");
    expect(within(review).getByRole("link", { name: "Second" })).toHaveAttribute("href", "/campaigns/b");
    expect(within(items[0]).getByText("Needs review")).toBeInTheDocument();
    expect(within(items[2]).getByText("Partly published")).toBeInTheDocument();
  });

  it("shows the time of a held Campaign", () => {
    mockCalendarData([]);
    mockReviewData([
      makeCampaign({
        title: "Held",
        status: "pending_approval",
        scheduled_at: "2026-07-23T09:00:00",
        posts: [post({ status: "pending", published_at: null, scheduled_at: "2026-07-23T09:00:00" })],
      }),
    ]);
    render(<ContentCalendar />);
    const review = screen.getByRole("region", { name: "Needs your attention" });
    expect(within(review).getByText(/^Scheduled/)).toHaveTextContent(
      /^Scheduled Thu 23 Jul 2026, \d{1,2}:\d{2} (AM|PM)\. Held until approved\.$/,
    );
  });

  it("shows a Partly published item's time only when it is still ahead", () => {
    mockCalendarData([]);
    mockReviewData([
      makeCampaign({
        id: "past",
        title: "Past",
        status: "partially_published",
        posts: [post({ status: "pending", published_at: null, scheduled_at: "2026-06-20T09:00:00" })],
      }),
      makeCampaign({
        id: "future",
        title: "Future",
        status: "partially_published",
        posts: [post({ status: "pending", published_at: null, scheduled_at: "2026-07-25T09:00:00" })],
      }),
    ]);
    render(<ContentCalendar />);
    const [past, future] = within(screen.getByRole("region", { name: "Needs your attention" })).getAllByRole("listitem");
    expect(within(past).getByText("Partly published")).toBeInTheDocument();
    expect(within(past).queryByText(/^Scheduled/)).not.toBeInTheDocument();
    expect(within(future).getByText(/^Scheduled/)).not.toHaveTextContent("Held until approved");
  });

  it("has an empty, loading and error state", () => {
    mockCalendarData([]);
    mockReviewData([]);
    const { unmount } = render(<ContentCalendar />);
    expect(screen.getByText("Nothing needs your attention.")).toBeInTheDocument();
    unmount();

    mockReviewData(undefined, { isLoading: true });
    const second = render(<ContentCalendar />);
    expect(screen.getByText("Loading Needs your attention")).toBeInTheDocument();
    second.unmount();

    mockReviewData(undefined, { isError: true });
    render(<ContentCalendar />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("These Campaigns did not load.");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(reviewRefetch).toHaveBeenCalled();
  });
});

describe("ContentCalendar mobile day strip", () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("max-width"),
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })) as unknown as typeof window.matchMedia;
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  function dayButtons() {
    return screen.getAllByRole("button").filter((b) => b.hasAttribute("data-day-key"));
  }

  it("renders a snap strip with one 56px button per day instead of the grid", () => {
    mockCalendarData([]);
    render(<ContentCalendar />);

    expect(screen.queryByRole("grid")).not.toBeInTheDocument();
    const strip = screen.getByRole("group", { name: /Days in July 2026/i });
    expect(strip.className).toContain("overflow-x-auto");
    expect(strip.className).toContain("snap-mandatory");

    const days = dayButtons();
    expect(days).toHaveLength(31);
    for (const d of days) {
      expect(d.className).toContain("min-w-[56px]");
      expect(d.className).toContain("snap-start");
    }
  });

  it("labels each day with its weekday and post count", () => {
    mockCalendarData([makeCampaign()]);
    render(<ContentCalendar />);
    expect(screen.getByRole("button", { name: "Tuesday, July 14, 2026, 1 post" })).toHaveTextContent("1");
    expect(screen.getByRole("button", { name: "Wednesday, July 1, 2026, nothing" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByText("Nothing scheduled on this day.")).toBeInTheDocument();
  });

  it("selects today (not day 1) when today is mid-month", () => {
    vi.setSystemTime(new Date("2026-07-17T12:00:00"));
    try {
      mockCalendarData([]);
      render(<ContentCalendar />);
      expect(screen.getByRole("button", { name: /Friday, July 17, 2026/i })).toHaveAttribute("aria-pressed", "true");
      expect(screen.getByRole("region", { name: /Friday, July 17/i })).toBeInTheDocument();
    } finally {
      vi.setSystemTime(new Date("2026-07-01T12:00:00Z"));
    }
  });

  it("shows the tapped day's posts in the panel as links", () => {
    mockCalendarData([makeCampaign({ id: "camp-14" })]);
    render(<ContentCalendar />);

    const day = screen.getByRole("button", { name: /July 14, 2026, 1 post/i });
    fireEvent.click(day);
    expect(day).toHaveAttribute("aria-pressed", "true");

    const panel = screen.getByRole("region", { name: /Tuesday, July 14/i });
    const row = within(panel).getByRole("link", { name: /^Spring launch, Instagram Reel, published/ });
    expect(row).toHaveAttribute("href", "/campaigns/camp-14");
    expect(row.className).toContain("min-h-11");
    expect(row).toHaveTextContent(/Instagram Reel, published \d{1,2}:\d{2} (AM|PM)/);
  });

  it("resets the selection to day 1 when changing month", () => {
    mockCalendarData([]);
    render(<ContentCalendar />);

    fireEvent.click(screen.getByRole("button", { name: /July 20, 2026/i }));
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Next month" }));
    });

    expect(dayButtons()).toHaveLength(31);
    expect(screen.getByRole("button", { name: /Saturday, August 1, 2026/i })).toHaveAttribute("aria-pressed", "true");
  });

  it("puts the review list under the month", () => {
    mockCalendarData([]);
    render(<ContentCalendar />);
    const strip = screen.getByRole("group", { name: /Days in July 2026/i });
    const review = screen.getByRole("region", { name: "Needs your attention" });
    expect(strip.compareDocumentPosition(review) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
