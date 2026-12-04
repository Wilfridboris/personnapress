import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// Mock next/navigation
const mockPush = vi.fn();
let mockSearch = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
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

// Mock hooks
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


function makeCampaign(overrides: Partial<{
  id: string;
  status: string;
  blog_html: string | null;
  created_at: string;
  updated_at: string;
  generation_job_status: string | null;
  image_url: string | null;
  skip_image: boolean;
  campaign_type: string;
  published_platforms: string[];
  scheduled_at: string | null;
  threads_post: string | null;
}> = {}) {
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
    campaign_type: "blog_full" as const,
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    generation_job_status: null,
    created_at: "2026-06-01T10:00:00Z",
    updated_at: "2026-06-01T10:00:00Z",
    ...overrides,
  };
}

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.clearAllMocks();
  mockSearch = "";
});

describe("CampaignList", () => {
  it("renders skeleton while loading", () => {
    vi.mocked(useCampaigns).mockReturnValue({ data: undefined, isLoading: true } as ReturnType<typeof useCampaigns>);
    const { container } = render(<CampaignList />, { wrapper });
    const group = container.querySelector('[aria-busy="true"]');
    expect(group).toBeTruthy();
    expect(screen.getByRole("status")).toHaveTextContent("Loading Content");
    // Same shape as the route's loading.tsx: five list rows.
    expect(group!.querySelectorAll('[data-skeleton="row"]')).toHaveLength(5);
  });

  it("renders campaign rows with title, status badge, date", () => {
    const campaign = makeCampaign();
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.getByText("My Campaign Title")).toBeInTheDocument();
    // The filter tab also reads "Needs review": scope to the row strip.
    expect(within(screen.getByTestId("campaign-card-strip")).getByText("Needs review")).toBeInTheDocument();
    expect(screen.getByText("Jun 1, 2026")).toBeInTheDocument();
  });

  it("titles a Threads-only Campaign from its post text (Kit section 1)", () => {
    const campaign = makeCampaign({ blog_html: null, threads_post: "Threads only words" });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.getByText("Threads only words")).toBeInTheDocument();
    expect(screen.queryByText("Untitled Campaign")).toBeNull();
  });

  it("shows empty state when no campaigns", () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [], total: 0 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.getByRole("heading", { level: 2, name: "No Campaigns yet." })).toBeInTheDocument();
    expect(screen.getByText("Start from notes, media, a recording or a week plan.")).toBeInTheDocument();
    // The Create choices inline, not a second Create action.
    expect(screen.queryByRole("link", { name: "Create" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Write from my notes" })).toHaveAttribute("href", "/campaigns/new");
  });

  it("shows loading, not the empty state, until the active client is known", () => {
    mockClientState = { activeClientId: null, isInitialized: false };
    (useCampaigns as ReturnType<typeof vi.fn>).mockReturnValue({ data: undefined, isLoading: false });
    const { rerender } = render(<CampaignList />);
    expect(screen.getByText("Loading Content")).toBeInTheDocument();
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();

    // No client at all: ask for one, never endless loading and never "No Campaigns yet."
    mockClientState = { activeClientId: null, isInitialized: true };
    rerender(<CampaignList basePath="/campaigns" />);
    expect(screen.getByRole("heading", { level: 2, name: "No client selected." })).toBeInTheDocument();
    expect(screen.getByText("Choose a client in the sidebar or create one.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "New Campaign" })).not.toBeInTheDocument();
    mockClientState = { activeClientId: "client-abc", isInitialized: true };
  });

  it("says the list could not be loaded instead of showing the empty state", () => {
    (useCampaigns as ReturnType<typeof vi.fn>).mockReturnValue({ data: undefined, isLoading: false, isError: true });
    const { rerender } = render(<CampaignList />);
    expect(screen.getByRole("alert")).toHaveTextContent("could not be loaded");
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();

    (useCampaigns as ReturnType<typeof vi.fn>).mockReturnValue({ data: undefined, isLoading: false });
    mockClientState = { activeClientId: null, isInitialized: true, loadFailed: true };
    rerender(<CampaignList basePath="/campaigns" />);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    mockClientState = { activeClientId: "client-abc", isInitialized: true };
  });

  function iconPlatforms() {
    return screen.queryAllByTestId("platform-icon").map((el) => el.getAttribute("data-platform"));
  }

  it("shows only the platforms a published campaign went to", () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [makeCampaign({ status: "published", published_platforms: ["x"] })], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(iconPlatforms()).toEqual(["x"]);
  });

  it("shows the published platforms on a partially published campaign", () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: {
        items: [makeCampaign({ status: "partially_published", published_platforms: ["x"] })],
        total: 1,
      },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(iconPlatforms()).toEqual(["x"]);
  });

  it("shows no platform icons when a published campaign has no published platforms", () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [makeCampaign({ status: "published" })], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(iconPlatforms()).toEqual([]);
  });

  it("shows no platform icons on rows that are not published", () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [makeCampaign({ status: "approved", published_platforms: ["x"] })], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(iconPlatforms()).toEqual([]);
  });

  it("shows Retry link for failed campaigns", () => {
    const campaign = makeCampaign({ id: "camp-fail", status: "failed" });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    const retryLink = screen.getByRole("link", { name: /Retry/i });
    expect(retryLink).toBeInTheDocument();
    expect(retryLink).toHaveAttribute("href", "/campaigns/camp-fail");
  });

  it("filter tab click updates URL", () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [], total: 0 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    fireEvent.click(screen.getByRole("tab", { name: "Published" }));
    expect(mockPush).toHaveBeenCalledWith(expect.stringContaining("status=published"));
    expect(mockPush).toHaveBeenCalledWith(expect.stringContaining("page=1"));
  });

  it("labels filters with the status set and filters on stored statuses", () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [], total: 0 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "All",
      "Needs review",
      "Approved",
      "Published",
      "Partly published",
      "Failed",
      "Rejected",
    ]);
    fireEvent.click(screen.getByRole("tab", { name: "Needs review" }));
    expect(mockPush).toHaveBeenLastCalledWith(expect.stringContaining("status=pending_approval"));
    fireEvent.click(screen.getByRole("tab", { name: "Partly published" }));
    expect(mockPush).toHaveBeenLastCalledWith(expect.stringContaining("status=partially_published"));
  });

  it("shows Scheduled with the time for an approved Campaign with a future scheduled_at", () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [makeCampaign({ status: "approved", scheduled_at: at })], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    const strip = screen.getByTestId("campaign-card-strip");
    const badge = within(strip).getByText("Scheduled").closest("[data-family]");
    expect(badge).toHaveTextContent(/^Scheduled, \w{3} \d{1,2} \w{3}, \d{1,2}:\d{2} (AM|PM)$/);
  });

  it("shows pagination controls when more than 20 campaigns", () => {
    const campaigns = Array.from({ length: 20 }, (_, i) =>
      makeCampaign({ id: `camp-${i}`, blog_html: `<h1>Campaign ${i}</h1>` })
    );
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: campaigns, total: 45 },
      isLoading: false,
    } as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.getByText(/Page 1 of 3/)).toBeInTheDocument();
    expect(screen.getByText("Previous")).toBeDisabled();
    expect(screen.getByText("Next")).not.toBeDisabled();
  });

  it("shows the Writing badge when generation_job_status is in_progress", () => {
    const campaign = makeCampaign({ generation_job_status: "in_progress" });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    const strip = screen.getByTestId("campaign-card-strip");
    const badge = within(strip).getByText("Writing").closest("[data-family]");
    expect(badge).toHaveAttribute("data-family", "moving");
    expect(badge).toHaveClass("border-dashed");
    expect(badge).not.toHaveAttribute("role");
    expect(within(strip).queryByText("Needs review")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows the Writing badge when generation_job_status is pending", () => {
    const campaign = makeCampaign({ generation_job_status: "pending" });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    const strip = screen.getByTestId("campaign-card-strip");
    expect(within(strip).getByText("Writing")).toBeInTheDocument();
    expect(within(strip).queryByText("Needs review")).not.toBeInTheDocument();
  });

  it("shows StatusBadge normally when generation_job_status is complete", () => {
    const campaign = makeCampaign({ generation_job_status: "complete", image_url: "https://example.com/img.png" });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    const strip = screen.getByTestId("campaign-card-strip");
    expect(within(strip).getByText("Needs review")).toBeInTheDocument();
    expect(within(strip).queryByText("Writing")).not.toBeInTheDocument();
  });

  it("shows No image chip when generation_job_status is complete, image_url is null, skip_image is false", () => {
    const campaign = makeCampaign({ generation_job_status: "complete", image_url: null, skip_image: false });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.getByText("No image")).toBeInTheDocument();
    expect(screen.getByLabelText("Featured image could not be generated")).toBeInTheDocument();
  });

  it("does not show No image chip when skip_image is true", () => {
    const campaign = makeCampaign({ generation_job_status: "complete", image_url: null, skip_image: true });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.queryByText("No image")).not.toBeInTheDocument();
  });

  it("does not show No image chip when image_url is present", () => {
    const campaign = makeCampaign({ generation_job_status: "complete", image_url: "https://example.com/img.png", skip_image: false });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.queryByText("No image")).not.toBeInTheDocument();
  });

  it("does not show No image chip for social_only campaigns that legitimately have no image", () => {
    const campaign = makeCampaign({ generation_job_status: "complete", image_url: null, skip_image: false, campaign_type: "social_only" as const });
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items: [campaign], total: 1 },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);

    render(<CampaignList />, { wrapper });

    expect(screen.queryByText("No image")).not.toBeInTheDocument();
  });
});

describe("CampaignList mobile UX (Story 22.2)", () => {
  function mockList(items: ReturnType<typeof makeCampaign>[], total = items.length) {
    vi.mocked(useCampaigns).mockReturnValue({
      data: { items, total },
      isLoading: false,
    } as unknown as ReturnType<typeof useCampaigns>);
  }

  it("renders each campaign as a mobile card with a bottom strip and a 44px Open link", () => {
    mockList([makeCampaign({ id: "camp-a" })]);
    const { container } = render(<CampaignList />, { wrapper });

    const strip = screen.getByTestId("campaign-card-strip");
    for (const cls of [
      "max-md:border-t",
      "max-md:border-border",
      "max-md:pt-2",
      "max-md:mt-2",
      "max-md:justify-between",
      "items-center",
    ]) {
      expect(strip).toHaveClass(cls);
    }

    const open = screen.getByRole("link", { name: /^Open/ });
    expect(open).toHaveAttribute("href", "/campaigns/camp-a");
    expect(open).toHaveClass("md:hidden", "min-h-[44px]", "bg-ink", "rounded-none");
    expect(open).toHaveAccessibleName(/My Campaign Title/);
    expect(strip).toContainElement(open);

    // Status badge sits in the same strip as the primary action
    expect(within(strip).getByText("Needs review")).toBeInTheDocument();

    // Card stack on mobile; desktop list classes kept
    const list = strip.closest(".divide-y");
    expect(list).toHaveClass(
      "border",
      "border-border",
      "divide-border",
      "max-md:flex",
      "max-md:flex-col",
      "max-md:gap-3",
      "max-md:border-0",
    );
    const card = strip.parentElement!;
    expect(card).toHaveClass("max-md:border", "max-md:w-full", "md:flex-row", "md:items-center", "md:justify-between");
    expect(card.className).not.toMatch(/(^|\s)sm:/);

    // Hover-only arrow is desktop only
    const hoverArrow = container.querySelector("svg.group-hover\\:opacity-100");
    expect(hoverArrow).toHaveClass("hidden", "md:inline-block");
  });

  it("uses Retry as the strip primary action for failed campaigns without a duplicate Open link", () => {
    mockList([makeCampaign({ id: "camp-fail", status: "failed" })]);
    render(<CampaignList />, { wrapper });

    const retry = screen.getByRole("link", { name: /Retry/i });
    expect(retry).toHaveAttribute("href", "/campaigns/camp-fail");
    expect(retry).toHaveClass("max-md:min-h-[44px]");
    expect(screen.getByTestId("campaign-card-strip")).toContainElement(retry);
    expect(screen.queryByRole("link", { name: /^Open/ })).not.toBeInTheDocument();
  });

  it("navigates via the Open link without triggering the row click handler", () => {
    mockList([makeCampaign({ id: "camp-a" })]);
    render(<CampaignList />, { wrapper });
    fireEvent.click(screen.getByRole("link", { name: /^Open/ }));
    expect(mockPush).not.toHaveBeenCalled();
  });

  it("renders the inline Create choices in the empty state and no other primary action", () => {
    mockList([]);
    const { container } = render(<CampaignList />, { wrapper });

    const empty = screen.getByText("No Campaigns yet.").parentElement!;
    expect(empty).toHaveAttribute("data-empty-state", "page");
    expect(empty).toHaveClass("border-dashed", "p-12", "text-center");

    const links = within(empty).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual([
      "Write from my notes",
      "Make clips from a recording",
      "Plan my week",
    ]);
    expect(links[1]).toHaveAttribute("href", "/clients/client-abc/clips?open=1");
    for (const link of links) {
      expect(link.getAttribute("aria-describedby")).toBeTruthy();
    }
    // No header button, empty-state button or mobile FAB besides the choices.
    expect(screen.getAllByRole("link")).toHaveLength(3);
    expect(screen.queryByRole("link", { name: "New Campaign" })).not.toBeInTheDocument();
    expect(container.querySelector(".fixed")).toBeNull();
  });

  it.each([
    ["a status filter", "status=failed", "/dashboard", undefined],
    ["a page past the end", "page=3", "/campaigns", "/campaigns"],
  ])("with %s and nothing to show, offers the whole list instead of the Create choices", (_, search, href, basePath) => {
    mockList([]);
    mockSearch = search;
    render(<CampaignList basePath={basePath} />, { wrapper });
    expect(screen.queryByText("No Campaigns yet.")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Write from my notes" })).not.toBeInTheDocument();
    const empty = screen.getByText("No Campaigns match this filter.").closest("[data-empty-state]");
    expect(empty).toHaveAttribute("data-empty-state", "inline");
    expect(screen.getByRole("link", { name: "Show all Campaigns" })).toHaveAttribute("href", href);
  });

  it("opens the campaign when empty strip space is tapped", () => {
    mockList([makeCampaign({ id: "camp-a" })]);
    render(<CampaignList />, { wrapper });
    fireEvent.click(screen.getByTestId("campaign-card-strip"));
    expect(mockPush).toHaveBeenCalledWith("/campaigns/camp-a");
  });

  it("does not render the Create choices when campaigns exist", () => {
    mockList([makeCampaign()]);
    render(<CampaignList />, { wrapper });
    expect(screen.queryByRole("link", { name: "Write from my notes" })).not.toBeInTheDocument();
  });

  it("gives filter tabs and pagination buttons a 44px mobile floor", () => {
    const campaigns = Array.from({ length: 20 }, (_, i) => makeCampaign({ id: `camp-${i}` }));
    mockList(campaigns, 45);
    render(<CampaignList />, { wrapper });

    for (const tab of screen.getAllByRole("tab")) {
      expect(tab).toHaveClass("max-md:min-h-[44px]");
    }
    expect(screen.getByRole("button", { name: /Previous/ })).toHaveClass("max-md:min-h-[44px]");
    expect(screen.getByRole("button", { name: /Next/ })).toHaveClass("max-md:min-h-[44px]");
  });
});
