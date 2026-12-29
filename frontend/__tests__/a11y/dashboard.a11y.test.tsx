import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Campaign, DashboardRecentResult, DashboardSummary as Summary } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

// Batch 15 (s43): WCAG 2.2 AA axe check for the Dashboard in its main states.

let mockClientState = {
  activeClientId: "client-abc" as string | null,
  isInitialized: true,
  loadFailed: false,
  clients: [{ id: "client-abc" }],
};
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: typeof mockClientState) => unknown) => selector(mockClientState),
}));
vi.mock("@/hooks/useSubscription", () => ({ useSubscription: () => ({ data: undefined }) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/dashboard",
}));
vi.mock("@/hooks/useDashboardSummary", () => ({ useDashboardSummary: vi.fn() }));

const { useDashboardSummary } = await import("@/hooks/useDashboardSummary");
import DashboardPage from "@/app/(app)/dashboard/page";
import { AppMain } from "@/components/layout/AppShell";
import DashboardLoading from "@/app/(app)/dashboard/loading";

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

const result: DashboardRecentResult = {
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
  published_at: "2026-06-18T09:02:00",
  permalink: "https://www.linkedin.com/feed/update/urn:li:share:1",
};

function summary(overrides: Partial<Summary> = {}): Summary {
  return { has_campaigns: true, needs_review: { items: [], total: 0 }, going_out_next: [], recent_results: [], ...overrides };
}

function mockQuery(state: { data?: Summary; isLoading?: boolean; isError?: boolean }) {
  vi.mocked(useDashboardSummary).mockReturnValue({
    data: state.data,
    isLoading: state.isLoading ?? false,
    isError: state.isError ?? false,
    fetchStatus: "idle",
    refetch: vi.fn(),
  } as unknown as ReturnType<typeof useDashboardSummary>);
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AppMain>
        <DashboardPage />
      </AppMain>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockClientState = { activeClientId: "client-abc", isInitialized: true, loadFailed: false, clients: [{ id: "client-abc" }] };
});

describe("Dashboard a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("loaded with data", async () => {
    mockQuery({
      data: summary({
        needs_review: {
          items: Array.from({ length: 5 }, (_, i) => makeCampaign({ id: `c${i}`, x_post: `Review me ${i}` })),
          total: 7,
        },
        going_out_next: [
          {
            campaign: makeCampaign({ id: "s1", status: "approved", x_post: "Soonest" }),
            article: null,
            scheduled_at: "2026-06-18T09:00:00",
            platforms: ["linkedin", "x"],
          },
          {
            campaign: null,
            article: { id: "a1", title: "Written in Blog" },
            scheduled_at: "2026-06-19T09:00:00",
            platforms: ["headless"],
          },
        ],
        recent_results: [result, { ...result, campaign_id: "camp-x", platform: "x", permalink: null }],
      }),
    });
    const { container } = renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Dashboard" })).toBeInTheDocument();
    expect(screen.getByText("Review me 0")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Recent results" })).toBeInTheDocument();
    expect(screen.getAllByText("Spring launch recap")).toHaveLength(2);
    await expectNoSeriousViolations(container);
  });

  it("nothing in any section", async () => {
    mockQuery({ data: summary() });
    const { container } = renderPage();
    expect(screen.getByText(/^Nothing needs review\./)).toBeInTheDocument();
    expect(screen.getByText(/^Nothing scheduled\./)).toBeInTheDocument();
    expect(screen.getByText(/^Nothing published yet\./)).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("empty: no Campaigns yet, with the Create choices", async () => {
    mockQuery({ data: summary({ has_campaigns: false }) });
    const { container } = renderPage();
    expect(screen.getByText("No Campaigns yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Write from my notes" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("no client selected", async () => {
    mockClientState = { activeClientId: null, isInitialized: true, loadFailed: false, clients: [] };
    mockQuery({});
    const { container } = renderPage();
    expect(screen.getByText("No client selected.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("error", async () => {
    mockQuery({ isError: true });
    const { container } = renderPage();
    expect(screen.getByText("The Dashboard did not load.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("loading the summary", async () => {
    mockQuery({ isLoading: true });
    const { container } = renderPage();
    expect(screen.getByRole("status")).toHaveTextContent("Loading Dashboard");
    await expectNoSeriousViolations(container);
  });

  it("loading the route (loading.tsx)", async () => {
    const { container } = render(
      <AppMain>
        <DashboardLoading />
      </AppMain>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Loading Dashboard");
    expect(container.querySelector("[aria-busy=true]")).not.toBeNull();
    await expectNoSeriousViolations(container);
  });
});
