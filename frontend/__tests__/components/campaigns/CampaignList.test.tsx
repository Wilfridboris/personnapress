import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, within, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// Mock next/navigation
const mockPush = vi.fn();
const mockReplace = vi.fn();
let mockSearch = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  useSearchParams: () => new URLSearchParams(mockSearch),
}));

// Mock zustand store
let mockClientState: { activeClientId: string | null; isInitialized: boolean; loadFailed?: boolean } = {
  activeClientId: "client-abc",
  isInitialized: true,
};
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: typeof mockClientState) => unknown) => selector(mockClientState),
}));

// The inline Create choices read the subscription: within limits here.
vi.mock("@/hooks/useSubscription", () => ({
  useSubscription: () => ({ data: undefined }),
}));

// The Dashboard summary module is imported for safePermalink only.
vi.mock("@/hooks/useDashboardSummary", () => ({ useDashboardSummary: vi.fn() }));

vi.mock("@/hooks/useCampaigns", () => ({
  useCampaigns: vi.fn(),
}));

// Icons are aria-hidden SVGs; tag them so a row's platforms can be read back.
vi.mock("@/components/ui/PlatformIcon", () => ({
  PlatformIcon: ({ platform }: { platform: string }) => (
    <span data-testid="platform-icon" data-platform={platform} />
  ),
}));

const { useCampaigns } = await import("@/hooks/useCampaigns");

import { CampaignList } from "@/components/campaigns/CampaignList";
import type { CampaignListItem, CampaignListPost } from "@/lib/types";

function post(overrides: Partial<CampaignListPost> = {}): CampaignListPost {
  return {
    platform: "instagram",
    post_format: "reel",
    status: "pending",
    permalink: null,
    published_at: null,
    scheduled_at: null,
    ...overrides,
  };
}

function makeCampaign(overrides: Partial<CampaignListItem> = {}): CampaignListItem {
  return {
    id: "camp-1",
    client_id: "client-abc",
    brain_dump: "test",
    blog_html: "<h1>My Campaign Title</h1><p>Body</p>",
    x_post: null,
    linkedin_post: null,
    image_url: null,
    image_alt: null,
    status: "pending_approval",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    campaign_type: "blog_full",
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    generation_job_status: null,
    created_at: "2026-06-01T10:00:00",
    updated_at: "2026-06-01T10:00:00",
    title: "My Campaign Title",
    source: "notes",
    published_at: null,
    posts: [],
    thumbnail: null,
    ...overrides,
  } as CampaignListItem;
}

function mockList(items: CampaignListItem[], total = items.length, extra: Record<string, unknown> = {}) {
  vi.mocked(useCampaigns).mockReturnValue({
    data: { items, total },
    isLoading: false,
    refetch: vi.fn(),
    ...extra,
  } as unknown as ReturnType<typeof useCampaigns>);
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function row(id = "camp-1") {
  return document.querySelector(`[data-campaign-row="${id}"]`) as HTMLElement;
}

function lastUrl(mock = mockPush): URL {
  const href = mock.mock.calls.at(-1)?.[0] as string;
  return new URL(href, "http://localhost");
}

beforeEach(() => {
  vi.clearAllMocks();
  mockSearch = "";
  mockClientState = { activeClientId: "client-abc", isInitialized: true };
});

describe("CampaignList states", () => {
  it("renders skeleton rows while loading", () => {
    vi.mocked(useCampaigns).mockReturnValue({ data: undefined, isLoading: true } as ReturnType<typeof useCampaigns>);
    const { container } = render(<CampaignList />, { wrapper });
    const group = container.querySelector('[aria-busy="true"]');
    expect(group).toBeTruthy();
    expect(screen.getByRole("status")).toHaveTextContent("Loading Content");
    expect(group!.querySelectorAll('[data-skeleton="row"]')).toHaveLength(5);
  });

  it("shows loading, not the empty state, until the active client is known", () => {
    mockClientState = { activeClientId: null, isInitialized: false };
    vi.mocked(useCampaigns).mockReturnValue({ data: undefined, isLoading: false } as ReturnType<typeof useCampaigns>);
    const { rerender } = render(<CampaignList />, { wrapper });
    expect(screen.getByText("Loading Content")).toBeInTheDocument();
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();

    mockClientState = { activeClientId: null, isInitialized: true };
    rerender(<CampaignList basePath="/campaigns" />);
    expect(screen.getByRole("heading", { level: 2, name: "No client selected." })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();
  });

  it("shows a kit InlineAlert with Try again when the list fails", () => {
    const refetch = vi.fn();
    vi.mocked(useCampaigns).mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      refetch,
    } as unknown as ReturnType<typeof useCampaigns>);
    render(<CampaignList />, { wrapper });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Campaigns could not be loaded.");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();
  });

  it("shows the kit 4.3 Content copy with the Create choices when nothing exists", () => {
    mockList([]);
    render(<CampaignList />, { wrapper });
    expect(screen.getByRole("heading", { level: 2, name: "No Campaigns yet." })).toBeInTheDocument();
    expect(screen.getByText("Start from notes, media, a recording or a week plan.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Write from my notes" })).toHaveAttribute("href", "/campaigns/new");
  });

  it.each([
    ["a status filter", "status=failed"],
    ["a platform filter", "platform=instagram"],
    ["a search", "q=spring"],
    ["a filter on a page past the end", "source=clip&page=3"],
  ])("with %s and nothing to show, offers Clear filters instead of the Create choices", (_, search) => {
    mockList([]);
    mockSearch = `${search}&keep=1`;
    render(<CampaignList />, { wrapper });
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();
    expect(screen.getByText("No Campaigns match these filters.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    const url = lastUrl();
    expect(url.pathname).toBe("/campaigns");
    for (const key of ["status", "platform", "post_format", "source", "q", "page"]) {
      expect(url.searchParams.has(key)).toBe(false);
    }
    // Keys the list does not own stay.
    expect(url.searchParams.get("keep")).toBe("1");
  });
});

describe("CampaignList failed and past-the-end states", () => {
  it("shows the alert, not No client selected or the empty state, when the client load failed", () => {
    mockClientState = { activeClientId: null, isInitialized: true, loadFailed: true };
    vi.mocked(useCampaigns).mockReturnValue({ data: undefined, isLoading: false } as ReturnType<typeof useCampaigns>);
    render(<CampaignList />, { wrapper });
    expect(screen.getByRole("alert")).toHaveTextContent("Campaigns could not be loaded.");
    expect(screen.queryByText("No client selected.")).not.toBeInTheDocument();
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();
    // Retrying the list cannot fix a failed client load: no Try again here.
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("on an unfiltered page past the end, offers page 1 and never reads Page 5 of 3", () => {
    mockSearch = "page=5";
    mockList([], 45);
    render(<CampaignList />, { wrapper });
    expect(screen.getByText("This page has no Campaigns.")).toBeInTheDocument();
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();
    expect(screen.queryByText("No Campaigns match these filters.")).not.toBeInTheDocument();
    expect(screen.getByText("Page 3 of 3")).toBeInTheDocument();
    expect(screen.queryByText("Page 5 of 3")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Go to page 1" }));
    expect(lastUrl().searchParams.has("page")).toBe(false);
  });

  it("goes from a page past the end to the last real page with Previous", () => {
    mockSearch = "page=5";
    mockList([], 45);
    render(<CampaignList />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: /Previous/ }));
    expect(lastUrl().searchParams.get("page")).toBe("3");
  });
});

describe("CampaignList rows", () => {
  it("renders each row as an interactive kit Card with one title link", () => {
    mockList([makeCampaign()]);
    render(<CampaignList />, { wrapper });
    const r = row();
    expect(r.tagName).toBe("LI");
    expect(r.closest("ul")).toHaveAccessibleName("Campaigns");
    const link = within(r).getByRole("link", { name: "My Campaign Title" });
    expect(link).toHaveAttribute("href", "/campaigns/camp-1");
    expect(link).toHaveAttribute("data-card-link");
    expect(within(r).getByText("Needs review")).toBeInTheDocument();
  });

  it("falls back to the frontend title when the server sends none", () => {
    mockList([makeCampaign({ title: "", blog_html: null, threads_post: "Threads only words" } as Partial<CampaignListItem>)]);
    render(<CampaignList />, { wrapper });
    expect(screen.getByRole("link", { name: "Threads only words" })).toBeInTheDocument();
  });

  it("draws the thumbnail: image, video tile with duration, or a placeholder tile", () => {
    mockList([
      makeCampaign({ id: "a", thumbnail: { kind: "image", url: "https://cdn.test/a.png", alt: "A cat", duration_seconds: null } }),
      makeCampaign({ id: "b", thumbnail: { kind: "video", url: null, alt: null, duration_seconds: 24 } }),
      makeCampaign({ id: "c", thumbnail: null }),
    ]);
    render(<CampaignList />, { wrapper });
    const img = within(row("a")).getByRole("img", { name: "A cat" });
    expect(img).toHaveAttribute("src", "https://cdn.test/a.png");
    expect(row("b").querySelector("[data-media-thumb]")).toBeTruthy();
    expect(within(row("b")).getByText("0:24")).toBeInTheDocument();
    expect(row("c").querySelector("[data-thumb-placeholder]")).toBeTruthy();
  });

  it.each([
    ["notes", "From notes"],
    ["media", "From media"],
    ["clip", "From a clip"],
  ] as const)("shows the source line for %s", (source, text) => {
    mockList([makeCampaign({ source })]);
    render(<CampaignList />, { wrapper });
    expect(within(row()).getByText(text)).toBeInTheDocument();
  });

  it("links a Plan My Week source to the week plan, raised above the card link", () => {
    mockList([makeCampaign({ source: "plan", roadmap_id: "rm-1" })]);
    render(<CampaignList />, { wrapper });
    const link = within(row()).getByRole("link", { name: /^Plan My Week/ });
    expect(link).toHaveAttribute("href", "/roadmap/rm-1/review");
    expect(link).toHaveClass("relative", "z-10");
  });

  it("shows one chip per post, only where a published Campaign went", () => {
    mockList([
      makeCampaign({
        status: "published",
        published_at: "2026-06-16T09:02:00",
        posts: [post({ platform: "x", post_format: "feed", status: "published", published_at: "2026-06-16T09:02:00" })],
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const chips = within(row()).getByRole("list", { name: "Posts" });
    expect(within(chips).getAllByRole("listitem").map((c) => c.textContent)).toEqual(["X Post, Published"]);
    expect(screen.getAllByTestId("platform-icon").map((el) => el.getAttribute("data-platform"))).toEqual(["x"]);
  });

  it("labels chips with the post state and marks failed ones", () => {
    mockList([
      makeCampaign({
        status: "partially_published",
        published_at: "2026-06-16T09:02:00",
        posts: [
          post({ status: "published", permalink: "https://instagram.com/p/1", published_at: "2026-06-16T09:02:00" }),
          post({ platform: "linkedin", post_format: "feed", status: "failed" }),
        ],
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const chips = within(row()).getAllByRole("listitem");
    expect(chips.map((c) => c.textContent)).toEqual(["Instagram Reel, Published", "LinkedIn Post, Failed"]);
    expect(chips[1]).toHaveClass("border-danger");
    expect(within(row()).getByText("Partly published")).toBeInTheDocument();
  });

  it("shows the first publish time, not the last edit", () => {
    mockList([
      makeCampaign({
        status: "published",
        published_at: "2026-06-16T09:02:00",
        updated_at: "2026-06-19T15:00:00",
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const time = row().querySelector("time")!;
    expect(time.parentElement).toHaveTextContent(/^Published \w{3} \d{1,2} \w{3} \d{4}, \d{1,2}:\d{2} (AM|PM)$/);
    expect(time).toHaveAttribute("dateTime", "2026-06-16T09:02:00.000Z");
  });

  it("shows the scheduled time for a post in the scheduled run", () => {
    const at = new Date(Date.now() + 2 * 86_400_000).toISOString();
    mockList([makeCampaign({ status: "approved", scheduled_at: at, posts: [post({ scheduled_at: at })] })]);
    render(<CampaignList />, { wrapper });
    expect(row().querySelector("time")!.parentElement).toHaveTextContent(/^Scheduled \w{3} \d{1,2} \w{3} \d{4}, /);
    expect(within(row()).getByText("Instagram Reel, Scheduled")).toBeInTheDocument();
    expect(within(row()).getByText("Scheduled", { selector: "[data-family] *, [data-family]" })).toBeInTheDocument();
  });

  it("says what goes out next and leads to a failed post while the others wait", () => {
    const at = new Date(Date.now() + 2 * 86_400_000).toISOString();
    mockList([
      makeCampaign({
        status: "approved",
        scheduled_at: at,
        published_at: "2026-06-16T09:02:00",
        failed_platforms: ["linkedin"],
        posts: [
          post({ platform: "x", post_format: "feed", status: "published", published_at: "2026-06-16T09:02:00" }),
          post({ platform: "linkedin", post_format: "feed", status: "failed" }),
          post({ scheduled_at: at }),
        ],
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const r = within(row());
    expect(row()).toHaveTextContent(/Goes out next: Instagram Reel, \w{3} \d{1,2} \w{3} \d{4}, /);
    expect(r.getByText("X Post, Published")).toBeInTheDocument();
    expect(r.getByText("LinkedIn Post, Failed")).toBeInTheDocument();
    expect(r.getByText("Instagram Reel, Scheduled")).toBeInTheDocument();
    expect(r.getByRole("link", { name: /^See what happened/ })).toHaveAttribute("href", "/campaigns/camp-1");
  });

  it("shows an approved Campaign whose Blog time has passed as late, not as Approved", () => {
    const at = new Date(Date.now() - 3_600_000).toISOString();
    mockList([makeCampaign({ status: "approved", article_scheduled_at: at, posts: [post()] })]);
    render(<CampaignList />, { wrapper });
    expect(row().querySelector("time")!.parentElement).toHaveTextContent(/^Blog was due \w{3} \d{1,2} \w{3} \d{4}, /);
    expect(row().querySelector("[data-family]")).toHaveTextContent(/^Scheduled$/);
  });

  it("falls back to the created date", () => {
    mockList([makeCampaign({ created_at: `${new Date().getFullYear()}-12-03T10:00:00` })]);
    render(<CampaignList />, { wrapper });
    expect(row().querySelector("time")!.parentElement).toHaveTextContent("Created 3 Dec");
  });

  it("adds a View live link per published post with a safe permalink", () => {
    mockList([
      makeCampaign({
        status: "published",
        published_at: "2026-06-16T09:02:00",
        posts: [
          post({ status: "published", permalink: "https://instagram.com/p/1" }),
          post({ platform: "x", post_format: "feed", status: "published", permalink: "javascript:alert(1)" }),
        ],
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const live = within(row()).getByRole("link", { name: "View live on Instagram, opens in a new tab" });
    expect(live).toHaveAttribute("href", "https://instagram.com/p/1");
    expect(live).toHaveAttribute("target", "_blank");
    expect(live).toHaveAttribute("rel", "noopener noreferrer");
    expect(live).toHaveClass("relative", "z-10");
    expect(within(row()).queryByRole("link", { name: /View live on X/ })).toBeNull();
  });

  it("leads a failed Campaign to what happened, raised, with no promise of a retry", () => {
    mockList([makeCampaign({ id: "camp-fail", status: "failed" })]);
    render(<CampaignList />, { wrapper });
    const retry = within(row("camp-fail")).getByRole("link", { name: /^See what happened/ });
    expect(retry).toHaveAttribute("href", "/campaigns/camp-fail");
    expect(retry.closest(".z-10")).toBeTruthy();
  });

  it("leads each post that may be live to its question, and never says Failed", () => {
    mockList([
      makeCampaign({
        status: "failed",
        posts: [post({ platform: "linkedin", post_format: "video", status: "failed" }), post({ status: "failed" })],
        unknown_result_platforms: ["instagram", "linkedin"],
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const r = within(row());
    expect(row()).not.toHaveTextContent("Failed");
    expect(r.getByText("May be live")).toBeInTheDocument();
    expect(r.getByText("LinkedIn Video, May be live")).toHaveClass("bg-highlighter", "border-ink");
    const link = r.getByRole("link", { name: /^Go to LinkedIn post/ });
    expect(link).toHaveAttribute("href", "/campaigns/camp-1#post-linkedin");
    expect(link).toHaveClass("relative", "z-10");
    expect(r.getByRole("link", { name: /^Go to Instagram post/ })).toHaveAttribute("href", "/campaigns/camp-1#post-instagram");
    expect(r.queryByRole("link", { name: /^See what happened/ })).toBeNull();
  });

  it("keeps the way to a real failure, and to a blog or removed post without a chip", () => {
    const linkedin = post({ platform: "linkedin", post_format: "video", status: "failed" });
    mockList([
      makeCampaign({
        id: "mixed",
        status: "partially_published",
        posts: [linkedin, post({ platform: "threads", post_format: "feed", status: "failed" })],
        unknown_result_platforms: ["linkedin"],
      }),
      makeCampaign({ id: "blog", status: "partially_published", posts: [], unknown_result_platforms: ["wordpress"] }),
      makeCampaign({
        id: "removed",
        status: "failed",
        posts: [linkedin],
        excluded_platforms: ["linkedin"],
        unknown_result_platforms: ["linkedin"],
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const what = (id: string) => within(row(id)).queryByRole("link", { name: /^See what happened/ });
    expect(what("mixed")).toBeInTheDocument();
    expect(within(row("mixed")).getByRole("link", { name: /^Go to LinkedIn post/ })).toBeInTheDocument();
    expect(within(row("mixed")).getByText("Threads Post, Failed")).toBeInTheDocument();
    expect(what("blog")).toHaveAttribute("href", "/campaigns/blog");
    expect(what("removed")).toBeInTheDocument();
    expect(within(row("removed")).getByText("May be live")).toBeInTheDocument();
    expect(row("removed").querySelector("[data-post-chip]")).toBeNull();
    expect(within(row("removed")).queryByRole("link", { name: /^Go to/ })).toBeNull();
  });

  it("keeps Revoice on approved and published Campaigns, raised", () => {
    mockList([makeCampaign({ status: "approved" })]);
    render(<CampaignList />, { wrapper });
    const revoice = within(row()).getByRole("button", { name: /re-voice/i });
    expect(revoice.closest(".z-10")).toBeTruthy();
  });

  it("reaches the title link, then each View live link, in order with Tab", async () => {
    const user = userEvent.setup();
    mockList([
      makeCampaign({
        status: "published",
        published_at: "2026-06-16T09:02:00",
        posts: [
          post({ status: "published", permalink: "https://instagram.com/p/1" }),
          post({ platform: "x", post_format: "feed", status: "published", permalink: "https://x.com/s/1" }),
        ],
      }),
    ]);
    render(<CampaignList />, { wrapper });
    const r = row();
    const title = within(r).getByRole("link", { name: "My Campaign Title" });
    title.focus();
    await user.tab();
    expect(document.activeElement).toHaveAccessibleName("View live on Instagram, opens in a new tab");
    await user.tab();
    expect(document.activeElement).toHaveAccessibleName("View live on X, opens in a new tab");
    // The title is the first focusable element of the row.
    const focusables = r.querySelectorAll("a[href], button");
    expect(focusables[0]).toBe(title);
  });
});

describe("CampaignList filters", () => {
  it("offers the kit 2.2 status options and filters by display key", () => {
    mockList([]);
    render(<CampaignList />, { wrapper });
    const group = screen.getByRole("radiogroup", { name: "Status" });
    expect(within(group).getAllByRole("radio").map((r) => r.textContent)).toEqual([
      "All",
      "Needs review",
      "Approved",
      "Scheduled",
      "Published",
      "Partly published",
      "Failed",
      "Rejected",
    ]);
    fireEvent.click(within(group).getByRole("radio", { name: "Needs review" }));
    expect(lastUrl().searchParams.get("status")).toBe("needs_review");
    fireEvent.click(within(group).getByRole("radio", { name: "Partly published" }));
    expect(lastUrl().searchParams.get("status")).toBe("partially_published");
  });

  it("reads an older stored status link as its display key", () => {
    mockSearch = "status=pending_approval";
    mockList([]);
    render(<CampaignList />, { wrapper });
    expect(screen.getByRole("radio", { name: "Needs review" })).toHaveAttribute("aria-checked", "true");
    expect(vi.mocked(useCampaigns).mock.calls.at(-1)?.[0]).toMatchObject({ status: "needs_review" });
  });

  it("sends every filter from the URL to the list query", () => {
    mockSearch = "status=scheduled&platform=instagram&post_format=reel&source=clip&q=spring&page=2";
    mockList([]);
    render(<CampaignList />, { wrapper });
    expect(vi.mocked(useCampaigns).mock.calls.at(-1)?.[0]).toMatchObject({
      clientId: "client-abc",
      status: "scheduled",
      platform: "instagram",
      postFormat: "reel",
      source: "clip",
      q: "spring",
      page: 2,
      perPage: 20,
    });
    expect(screen.getByLabelText("Platform")).toHaveValue("instagram");
    expect(screen.getByLabelText("Format")).toHaveValue("reel");
    expect(screen.getByLabelText("Source")).toHaveValue("clip");
    expect(screen.getByLabelText("Search")).toHaveValue("spring");
  });

  it("ignores filter values the list does not know", () => {
    mockSearch = "status=bogus&platform=myspace";
    mockList([]);
    render(<CampaignList />, { wrapper });
    expect(vi.mocked(useCampaigns).mock.calls.at(-1)?.[0]).toMatchObject({ status: undefined, platform: undefined });
  });

  it.each([
    ["Platform", "linkedin", "platform"],
    ["Format", "carousel", "post_format"],
    ["Source", "plan", "source"],
  ])("changing %s sets the URL and resets to page 1", (label, value, key) => {
    mockSearch = "page=3&status=published";
    mockList([]);
    render(<CampaignList />, { wrapper });
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
    const url = lastUrl();
    expect(url.searchParams.get(key)).toBe(value);
    expect(url.searchParams.get("status")).toBe("published");
    expect(url.searchParams.has("page")).toBe(false);
  });

  describe("search", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it("updates the URL 300 ms after typing stops", () => {
      mockSearch = "page=2";
      mockList([]);
      render(<CampaignList />, { wrapper });
      const input = screen.getByLabelText("Search");
      fireEvent.change(input, { target: { value: "spr" } });
      act(() => vi.advanceTimersByTime(200));
      fireEvent.change(input, { target: { value: "spring" } });
      act(() => vi.advanceTimersByTime(299));
      expect(mockReplace).not.toHaveBeenCalled();
      act(() => vi.advanceTimersByTime(1));
      // Replace, not push: no history entry per search term.
      expect(mockReplace).toHaveBeenCalledTimes(1);
      expect(mockPush).not.toHaveBeenCalled();
      const url = lastUrl(mockReplace);
      expect(url.searchParams.get("q")).toBe("spring");
      expect(url.searchParams.has("page")).toBe(false);
    });

    it("builds the search URL from the latest params, so a select change while it waits is kept", () => {
      mockList([]);
      const { rerender } = render(<CampaignList />, { wrapper });
      fireEvent.change(screen.getByLabelText("Search"), { target: { value: "spring" } });
      act(() => vi.advanceTimersByTime(100));
      fireEvent.change(screen.getByLabelText("Platform"), { target: { value: "linkedin" } });
      expect(lastUrl().searchParams.get("platform")).toBe("linkedin");
      // The router lands the platform change before the search fires.
      mockSearch = "platform=linkedin";
      rerender(<CampaignList />);
      act(() => vi.advanceTimersByTime(300));
      const url = lastUrl(mockReplace);
      expect(url.searchParams.get("q")).toBe("spring");
      expect(url.searchParams.get("platform")).toBe("linkedin");
    });

    it("keeps a Back navigation that lands while a search waits", () => {
      mockSearch = "status=published&source=clip";
      mockList([]);
      const { rerender } = render(<CampaignList />, { wrapper });
      fireEvent.change(screen.getByLabelText("Search"), { target: { value: "spring" } });
      act(() => vi.advanceTimersByTime(100));
      mockSearch = "status=published";
      rerender(<CampaignList />);
      act(() => vi.advanceTimersByTime(300));
      const url = lastUrl(mockReplace);
      expect(url.searchParams.get("q")).toBe("spring");
      expect(url.searchParams.get("status")).toBe("published");
      expect(url.searchParams.has("source")).toBe(false);
    });

    it("limits the search to 200 characters", () => {
      mockList([]);
      render(<CampaignList />, { wrapper });
      expect(screen.getByLabelText("Search")).toHaveAttribute("maxLength", "200");
    });

    it("removes q from the URL when the search is emptied", () => {
      mockSearch = "q=spring";
      mockList([]);
      render(<CampaignList />, { wrapper });
      fireEvent.change(screen.getByLabelText("Search"), { target: { value: "" } });
      act(() => vi.advanceTimersByTime(300));
      expect(lastUrl(mockReplace).searchParams.has("q")).toBe(false);
    });
  });
});

describe("CampaignList pagination", () => {
  it("shows 20 per page with Previous, Page 1 of 3 and Next", () => {
    const campaigns = Array.from({ length: 20 }, (_, i) => makeCampaign({ id: `camp-${i}`, title: `Campaign ${i}` }));
    mockList(campaigns, 45);
    render(<CampaignList />, { wrapper });
    expect(screen.getByText("Page 1 of 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Previous/ })).toBeDisabled();
    const next = screen.getByRole("button", { name: /Next/ });
    expect(next).not.toBeDisabled();
    expect(next).toHaveClass("max-md:min-h-[44px]");
    fireEvent.click(next);
    expect(lastUrl().searchParams.get("page")).toBe("2");
  });

  it("drops page from the URL when going back to page 1", () => {
    mockSearch = "page=2&source=clip";
    mockList([makeCampaign()], 45);
    render(<CampaignList />, { wrapper });
    expect(screen.getByText("Page 2 of 3")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Previous/ }));
    const url = lastUrl();
    expect(url.searchParams.has("page")).toBe(false);
    expect(url.searchParams.get("source")).toBe("clip");
  });

  it("hides pagination on a single page", () => {
    mockList([makeCampaign()], 1);
    render(<CampaignList />, { wrapper });
    expect(screen.queryByRole("navigation", { name: "Pages" })).toBeNull();
  });
});
