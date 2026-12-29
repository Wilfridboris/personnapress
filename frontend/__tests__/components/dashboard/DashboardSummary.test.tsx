import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Campaign, DashboardRecentResult, DashboardSummary as Summary } from "@/lib/types";

interface MockClientState {
  activeClientId: string | null;
  isInitialized: boolean;
  loadFailed?: boolean;
  clients: { id: string }[];
}
let mockClientState: MockClientState = {
  activeClientId: "client-abc",
  isInitialized: true,
  clients: [{ id: "client-abc" }],
};
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: typeof mockClientState) => unknown) => selector(mockClientState),
}));

// The inline Create choices read the subscription: within limits here.
vi.mock("@/hooks/useSubscription", () => ({
  useSubscription: () => ({ data: undefined }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/dashboard",
}));

vi.mock("@/hooks/useDashboardSummary", () => ({
  useDashboardSummary: vi.fn(),
}));

// Icons are aria-hidden SVGs; tag them so a row's platforms can be read back.
vi.mock("@/components/ui/PlatformIcon", () => ({
  PlatformIcon: ({ platform }: { platform: string }) => (
    <span data-testid="platform-icon" data-platform={platform} />
  ),
}));

const { useDashboardSummary } = await import("@/hooks/useDashboardSummary");
import { useUIStore } from "@/lib/stores/useUIStore";

import { DashboardSummary, formatDashboardTime } from "@/components/dashboard/DashboardSummary";
import DashboardLoading from "@/app/(app)/dashboard/loading";

/** A naive UTC server time for a local wall time, so the test holds in any zone. */
function serverTime(year: number, month: number, day: number, hour: number, minute = 0): string {
  return new Date(year, month - 1, day, hour, minute).toISOString().slice(0, 19);
}

function makeCampaign(overrides: Partial<Campaign> = {}): Campaign {
  return {
    id: "camp-1",
    client_id: "client-abc",
    generation_job_status: "complete",
    published_platforms: [],
    brain_dump: "notes",
    blog_html: null,
    x_post: "A Campaign",
    linkedin_post: null,
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    image_url: null,
    image_alt: null,
    status: "pending_approval",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    campaign_type: "social_only",
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    created_at: "2026-12-01T09:00:00",
    updated_at: "2026-12-01T09:00:00",
    ...overrides,
  };
}

function makeResult(overrides: Partial<DashboardRecentResult> = {}): DashboardRecentResult {
  return {
    campaign_id: "camp-r",
    campaign: {
      blog_html: null,
      x_post: null,
      linkedin_post: "Spring launch recap",
      facebook_post: null,
      instagram_caption: null,
      threads_post: null,
      origin: null,
    },
    platform: "linkedin",
    post_format: "feed",
    published_at: serverTime(2026, 6, 18, 9, 2),
    permalink: "https://www.linkedin.com/feed/update/urn:li:share:1",
    ...overrides,
  };
}

function summary(overrides: Partial<Summary> = {}): Summary {
  return {
    has_campaigns: true,
    needs_review: { items: [], total: 0 },
    going_out_next: [],
    recent_results: [],
    ...overrides,
  };
}

const refetch = vi.fn();

function mockQuery(state: { data?: Summary; isLoading?: boolean; isError?: boolean; fetchStatus?: string }) {
  vi.mocked(useDashboardSummary).mockReturnValue({
    data: state.data,
    isLoading: state.isLoading ?? false,
    isError: state.isError ?? false,
    fetchStatus: state.fetchStatus ?? "idle",
    refetch,
  } as unknown as ReturnType<typeof useDashboardSummary>);
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function section(name: string): HTMLElement {
  return screen.getByRole("region", { name });
}

beforeEach(() => {
  vi.clearAllMocks();
  mockClientState = { activeClientId: "client-abc", isInitialized: true, clients: [{ id: "client-abc" }] };
  useUIStore.setState({ isCreateDialogOpen: false });
});

describe("formatDashboardTime", () => {
  it("reads a naive server time as UTC and shows it in the browser zone", () => {
    expect(formatDashboardTime(serverTime(2026, 6, 18, 9, 0))?.text).toBe("Thu 18 Jun 2026, 9:00 AM");
    expect(formatDashboardTime(serverTime(2026, 6, 18, 21, 5))?.text).toBe("Thu 18 Jun 2026, 9:05 PM");
  });

  it("gives nothing for a missing or invalid time", () => {
    expect(formatDashboardTime(null)).toBeUndefined();
    expect(formatDashboardTime("not a date")).toBeUndefined();
  });
});

describe("DashboardSummary", () => {
  it("shows the Dashboard skeleton while loading", () => {
    mockQuery({ isLoading: true });
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("status")).toHaveTextContent("Loading Dashboard");
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
    expect(screen.queryByText(/Nothing needs review\.|No Campaigns yet\.|No client selected\./)).toBeNull();
  });

  it("shows the skeleton until the active Client is known", () => {
    mockClientState = { activeClientId: null, isInitialized: false, clients: [] };
    mockQuery({});
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("status")).toHaveTextContent("Loading Dashboard");
  });

  it("route loading.tsx has the same three sections under a header without an action", () => {
    const { container } = render(<DashboardLoading />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading Dashboard");
    expect(container.querySelectorAll('[data-skeleton="header"]')).toHaveLength(1);
    expect(container.querySelector('[data-skeleton="header"] .h-11')).toBeNull();
    expect(container.querySelectorAll('[data-skeleton="card"]')).toHaveLength(3);
  });

  it("asks for a Client when none is active", () => {
    mockClientState = { activeClientId: null, isInitialized: true, clients: [] };
    mockQuery({});
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("heading", { level: 2, name: "No client selected." })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
  });

  it("offers Try again when the Dashboard does not load", () => {
    mockQuery({ isError: true });
    render(<DashboardSummary />, { wrapper });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("The Dashboard did not load.");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("shows only the Create choices for a Client with no Campaigns", () => {
    mockQuery({ data: summary({ has_campaigns: false }) });
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("heading", { level: 2, name: "No Campaigns yet." })).toBeInTheDocument();
    expect(screen.getByText("Start from notes, media, a recording or a week plan, or write an article.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Write from my notes" })).toHaveAttribute("href", "/campaigns/new");
    expect(screen.queryByRole("heading", { name: "Needs review" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Going out next" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Recent results" })).toBeNull();
  });

  it("lists 5 of 7 to review and links to Content filtered to Needs review", () => {
    const items = Array.from({ length: 5 }, (_, i) => makeCampaign({ id: `c${i}`, x_post: `Review me ${i}` }));
    mockQuery({ data: summary({ needs_review: { items, total: 7 } }) });
    render(<DashboardSummary />, { wrapper });

    const review = section("Needs review");
    expect(within(review).getByRole("heading", { level: 2, name: "Needs review" })).toBeInTheDocument();
    const rows = within(review).getAllByRole("listitem");
    expect(rows).toHaveLength(5);
    expect(within(rows[0]).getByRole("link", { name: "Review me 0" })).toHaveAttribute("href", "/campaigns/c0");
    expect(within(rows[0]).getByText("Needs review")).toBeInTheDocument();
    expect(within(review).getByRole("link", { name: "See all 7 in Content" })).toHaveAttribute(
      "href",
      "/campaigns?status=pending_approval"
    );
  });

  it("has no See all link when the rows are the whole set", () => {
    const items = [makeCampaign({ id: "c1" }), makeCampaign({ id: "c2", x_post: "Second" })];
    mockQuery({ data: summary({ needs_review: { items, total: 2 } }) });
    render(<DashboardSummary />, { wrapper });
    expect(within(section("Needs review")).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.queryByRole("link", { name: /See all/ })).toBeNull();
  });

  it("says nothing needs review and still renders the other sections", () => {
    mockQuery({ data: summary() });
    render(<DashboardSummary />, { wrapper });
    expect(within(section("Needs review")).getByText(/Nothing needs review\./)).toBeInTheDocument();
    expect(screen.getByText(/New Campaigns appear here when they are written\./)).toBeInTheDocument();
    expect(within(section("Going out next")).getByText(/Nothing scheduled\./)).toBeInTheDocument();
    expect(screen.getByText(/Campaigns and articles you schedule appear here\./)).toBeInTheDocument();
    expect(within(section("Recent results")).getByText(/Nothing published yet\./)).toBeInTheDocument();
    expect(screen.getByText(/Published posts appear here with a link to the live post\./)).toBeInTheDocument();
  });

  it("lists scheduled Campaigns in order with local time and platform names", () => {
    mockQuery({
      data: summary({
        going_out_next: [
          {
            campaign: makeCampaign({ id: "s1", status: "approved", x_post: "Soonest" }),
            article: null,
            scheduled_at: serverTime(2026, 6, 18, 9, 0),
            platforms: ["linkedin", "x"],
          },
          {
            campaign: makeCampaign({ id: "s2", status: "approved", x_post: "Later" }),
            article: null,
            scheduled_at: serverTime(2026, 6, 19, 14, 30),
            platforms: ["facebook_page", "instagram", "threads"],
          },
        ],
      }),
    });
    render(<DashboardSummary />, { wrapper });

    const going = section("Going out next");
    const rows = within(going).getAllByRole("list")[0].children;
    expect(rows).toHaveLength(2);
    const first = rows[0] as HTMLElement;
    expect(within(first).getByRole("link", { name: "Soonest" })).toHaveAttribute("href", "/campaigns/s1");
    expect(within(first).getByText("Thu 18 Jun 2026, 9:00 AM").tagName).toBe("TIME");
    const platforms = within(first).getByRole("list", { name: "Platforms" });
    expect(within(platforms).getAllByTestId("platform-icon").map((i) => i.dataset.platform)).toEqual(["linkedin", "x"]);
    expect(within(platforms).getByText("LinkedIn")).toHaveClass("sr-only");
    expect(within(platforms).getByText("X")).toHaveClass("sr-only");
    const second = rows[1] as HTMLElement;
    expect(within(second).getByText("Fri 19 Jun 2026, 2:30 PM")).toBeInTheDocument();
    expect(within(second).getByText("Facebook")).toBeInTheDocument();
  });

  it("shows a Campaign once per time, each with its own platforms", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const campaign = makeCampaign({ id: "s1", status: "approved", x_post: "Several times" });
    const run = (day: number, platforms: string[]) => ({
      campaign,
      article: null,
      scheduled_at: serverTime(2026, 6, day, 9, 0),
      platforms,
    });
    mockQuery({ data: summary({ going_out_next: [run(18, ["x"]), run(19, ["linkedin", "threads"])] }) });
    render(<DashboardSummary />, { wrapper });
    const rows = [...within(section("Going out next")).getAllByRole("list")[0].children] as HTMLElement[];
    expect(rows.map((r) => within(r).getAllByTestId("platform-icon").map((i) => i.dataset.platform))).toEqual([
      ["x"],
      ["linkedin", "threads"],
    ]);
    expect(within(rows[1]).getByText("Fri 19 Jun 2026, 9:00 AM")).toBeInTheDocument();
    // No two rows with one React key.
    expect(error).not.toHaveBeenCalled();
    error.mockRestore();
  });

  it("links an article written directly in Blog to the article", () => {
    mockQuery({
      data: summary({
        going_out_next: [
          {
            campaign: null,
            article: { id: "a1", title: "Written in Blog" },
            scheduled_at: serverTime(2026, 6, 18, 9, 0),
            platforms: ["headless"],
          },
        ],
      }),
    });
    render(<DashboardSummary />, { wrapper });
    const going = section("Going out next");
    expect(within(going).getByRole("link", { name: "Written in Blog" })).toHaveAttribute("href", "/articles/a1");
    expect(within(going).getByText("Blog")).toHaveClass("sr-only");
  });

  it("shows two rows for a Campaign whose posts and Blog go out at different times", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const campaign = makeCampaign({ id: "s1", status: "approved", x_post: "The posts" });
    const article = { id: "a1", title: "The article" };
    mockQuery({
      data: summary({
        going_out_next: [
          { campaign, article: null, scheduled_at: serverTime(2026, 6, 18, 9, 0), platforms: ["x"] },
          { campaign, article, scheduled_at: serverTime(2026, 6, 19, 9, 0), platforms: ["headless"] },
        ],
      }),
    });
    render(<DashboardSummary />, { wrapper });
    const going = section("Going out next");
    expect(within(going).getByRole("link", { name: "The posts" })).toHaveAttribute("href", "/campaigns/s1");
    expect(within(going).getByRole("link", { name: "The article" })).toHaveAttribute("href", "/articles/a1");
    // Two rows of one Campaign must not share a key.
    expect(error).not.toHaveBeenCalled();
    error.mockRestore();
  });

  it("opens the Campaign when its posts and Blog go out together", () => {
    mockQuery({
      data: summary({
        going_out_next: [
          {
            campaign: makeCampaign({ id: "s1", status: "approved", x_post: "Together" }),
            article: { id: "a1", title: "The article" },
            scheduled_at: serverTime(2026, 6, 18, 9, 0),
            platforms: ["x", "headless"],
          },
        ],
      }),
    });
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("link", { name: "Together" })).toHaveAttribute("href", "/campaigns/s1");
    expect(screen.queryByRole("link", { name: "The article" })).toBeNull();
  });

  it("says that posts go out too when their platforms are not known", () => {
    mockQuery({
      data: summary({
        going_out_next: [
          {
            campaign: makeCampaign({ id: "s1", status: "approved", x_post: "Together" }),
            article: { id: "a1", title: "The article" },
            scheduled_at: serverTime(2026, 6, 18, 9, 0),
            platforms: ["headless"],
            has_social_posts: true,
          },
        ],
      }),
    });
    render(<DashboardSummary />, { wrapper });
    const going = section("Going out next");
    expect(within(going).getByRole("link", { name: "Together" })).toHaveAttribute("href", "/campaigns/s1");
    expect(within(going).getByText("Posts and Blog")).toBeInTheDocument();
  });

  it("shows a scheduled article for a Client with no Campaigns", () => {
    mockQuery({
      data: summary({
        has_campaigns: false,
        going_out_next: [
          {
            campaign: null,
            article: { id: "a1", title: "Written in Blog" },
            scheduled_at: serverTime(2026, 6, 18, 9, 0),
            platforms: ["headless"],
          },
        ],
      }),
    });
    render(<DashboardSummary />, { wrapper });
    expect(within(section("Going out next")).getByRole("link", { name: "Written in Blog" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "No Campaigns yet." })).toBeInTheDocument();
  });

  it("shows View live only for a post with a link, named for the platform", () => {
    mockQuery({
      data: summary({
        recent_results: [
          makeResult(),
          makeResult({
            campaign_id: "camp-x",
            platform: "x",
            permalink: null,
            campaign: { ...makeResult().campaign, linkedin_post: null, x_post: "Short X post" },
          }),
        ],
      }),
    });
    render(<DashboardSummary />, { wrapper });

    const results = section("Recent results");
    const rows = within(results).getAllByRole("listitem");
    expect(rows).toHaveLength(2);

    const linkedin = rows[0];
    expect(within(linkedin).getByText("LinkedIn Post")).toBeInTheDocument();
    expect(within(linkedin).getByRole("link", { name: "Spring launch recap" })).toHaveAttribute("href", "/campaigns/camp-r");
    expect(within(linkedin).getByText(/^Published/)).toHaveTextContent("Published Thu 18 Jun 2026, 9:02 AM");
    const live = within(linkedin).getByRole("link", { name: "View live on LinkedIn, opens in a new tab" });
    expect(live).toHaveAttribute("href", "https://www.linkedin.com/feed/update/urn:li:share:1");
    expect(live).toHaveAttribute("target", "_blank");
    expect(live).toHaveAttribute("rel", "noopener noreferrer");
    expect(live).toHaveTextContent("View live");

    const x = rows[1];
    expect(within(x).getByText("X Post")).toBeInTheDocument();
    expect(within(x).getByRole("link", { name: "Short X post" })).toHaveAttribute("href", "/campaigns/camp-x");
    expect(within(x).queryByRole("link", { name: /View live/ })).toBeNull();
  });

  it("names a non-feed format with the format label", () => {
    mockQuery({ data: summary({ recent_results: [makeResult({ platform: "instagram", post_format: "carousel" })] }) });
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByText("Instagram Carousel")).toBeInTheDocument();
  });

  it("says the Client list failed and to refresh when it could not load", () => {
    mockClientState = { activeClientId: null, isInitialized: true, loadFailed: true, clients: [] };
    mockQuery({});
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("alert")).toHaveTextContent("The Dashboard did not load. Refresh the page to try again.");
  });

  it("keeps the skeleton for a paused query with no data", () => {
    mockQuery({ fetchStatus: "paused" });
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("status")).toHaveTextContent("Loading Dashboard");
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("treats a saved Client missing from the loaded list as no Client", () => {
    mockClientState = { activeClientId: "gone", isInitialized: true, clients: [{ id: "client-abc" }] };
    mockQuery({});
    render(<DashboardSummary />, { wrapper });
    expect(screen.getByRole("heading", { level: 2, name: "No client selected." })).toBeInTheDocument();
    expect(useDashboardSummary).toHaveBeenLastCalledWith(null);
  });

  it("keeps the saved Client while the list has not loaded", () => {
    mockClientState = { activeClientId: "saved", isInitialized: true, loadFailed: true, clients: [] };
    mockQuery({ data: summary() });
    render(<DashboardSummary />, { wrapper });
    expect(useDashboardSummary).toHaveBeenLastCalledWith("saved");
    expect(section("Needs review")).toBeInTheDocument();
  });

  it("shows the alert above the earlier sections when a refetch fails", () => {
    const items = [makeCampaign({ id: "c1", x_post: "Still here" })];
    mockQuery({ data: summary({ needs_review: { items, total: 1 } }), isError: true });
    render(<DashboardSummary />, { wrapper });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("The Dashboard did not load.");
    const review = section("Needs review");
    expect(within(review).getByRole("link", { name: "Still here" })).toBeInTheDocument();
    expect(alert.compareDocumentPosition(review) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it.each(["javascript:alert(1)", "data:text/html,<p>hi</p>", "/relative/path"])(
    "shows no View live for an unsafe link (%s)",
    (permalink) => {
      mockQuery({ data: summary({ recent_results: [makeResult({ permalink })] }) });
      render(<DashboardSummary />, { wrapper });
      const row = within(section("Recent results")).getAllByRole("listitem")[0];
      expect(within(row).queryByRole("link", { name: /View live/ })).toBeNull();
      expect(within(row).getByRole("link", { name: "Spring launch recap" })).toBeInTheDocument();
    }
  );

  it("caps long titles at two lines and keeps the full title as the name", () => {
    const long = "A very long Campaign title ".repeat(10).trim();
    mockQuery({
      data: summary({
        needs_review: { items: [makeCampaign({ x_post: long })], total: 1 },
        recent_results: [makeResult({ campaign: { ...makeResult().campaign, linkedin_post: long } })],
      }),
    });
    render(<DashboardSummary />, { wrapper });
    const links = [
      within(section("Needs review")).getByRole("link", { name: /^A very long Campaign title/ }),
      within(section("Recent results")).getByRole("link", { name: /^A very long Campaign title/ }),
    ];
    for (const link of links) {
      expect(link).toHaveClass("break-words", "min-w-0");
      expect(link.firstElementChild).toHaveClass("line-clamp-2");
      // 44px to press on a phone: 20px of text and 12px on both sides, taken back by the margin.
      expect(link).toHaveClass("max-md:py-3", "max-md:-my-3");
    }
  });

  it("offers Create under Nothing needs review, opening the Create dialog", () => {
    mockQuery({ data: summary() });
    render(<DashboardSummary />, { wrapper });
    const review = section("Needs review");
    fireEvent.click(within(review).getByRole("button", { name: "Create" }));
    expect(useUIStore.getState().isCreateDialogOpen).toBe(true);
  });
});
