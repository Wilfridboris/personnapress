import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { CampaignListItem, CampaignListPost } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

// Batch 15 (s43): WCAG 2.2 AA axe check for the Content list in its main states.

let mockSearch = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(mockSearch),
  usePathname: () => "/campaigns",
}));
let mockClientState: { activeClientId: string | null; isInitialized: boolean; loadFailed?: boolean } = {
  activeClientId: "client-abc",
  isInitialized: true,
};
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: typeof mockClientState) => unknown) => selector(mockClientState),
}));
vi.mock("@/hooks/useSubscription", () => ({ useSubscription: () => ({ data: undefined }) }));
vi.mock("@/hooks/useDashboardSummary", () => ({ useDashboardSummary: vi.fn() }));
vi.mock("@/hooks/useCampaigns", () => ({ useCampaigns: vi.fn() }));

const { useCampaigns } = await import("@/hooks/useCampaigns");
import CampaignsPage from "@/app/(app)/campaigns/page";
import { AppMain } from "@/components/layout/AppShell";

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

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AppMain>
        <CampaignsPage />
      </AppMain>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockSearch = "";
  mockClientState = { activeClientId: "client-abc", isInitialized: true };
});

describe("Content a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("loaded with rows of every kind, over several pages", async () => {
    mockList(
      [
        makeCampaign({ id: "a", thumbnail: { kind: "image", url: "https://cdn.test/a.png", alt: "A cat", duration_seconds: null } }),
        makeCampaign({ id: "b", source: "media", thumbnail: { kind: "video", url: null, alt: null, duration_seconds: 24 } }),
        makeCampaign({ id: "c", source: "plan", roadmap_id: "rm-1" }),
        makeCampaign({
          id: "d",
          status: "partially_published",
          published_at: "2026-06-16T09:02:00",
          posts: [
            post({ status: "published", permalink: "https://instagram.com/p/1", published_at: "2026-06-16T09:02:00" }),
            post({ platform: "linkedin", post_format: "feed", status: "failed" }),
          ],
        }),
        makeCampaign({ id: "e", status: "failed" }),
        makeCampaign({ id: "f", status: "approved", source: "clip" }),
      ],
      45,
    );
    const { container } = renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Content" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Campaigns" }).querySelectorAll(":scope > li")).toHaveLength(6);
    expect(screen.getByRole("navigation", { name: "Pages" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("empty: no Campaigns yet, with the Create choices", async () => {
    mockList([]);
    const { container } = renderPage();
    expect(screen.getByText("No Campaigns yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Write from my notes" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("empty under a filter", async () => {
    mockSearch = "status=failed&q=spring";
    mockList([]);
    const { container } = renderPage();
    expect(screen.getByText("No Campaigns match these filters.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("error", async () => {
    vi.mocked(useCampaigns).mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      refetch: vi.fn(),
    } as unknown as ReturnType<typeof useCampaigns>);
    const { container } = renderPage();
    expect(screen.getByText("Campaigns could not be loaded.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("loading", async () => {
    vi.mocked(useCampaigns).mockReturnValue({ data: undefined, isLoading: true } as ReturnType<typeof useCampaigns>);
    const { container } = renderPage();
    expect(screen.getByRole("status")).toHaveTextContent("Loading Content");
    await expectNoSeriousViolations(container);
  });

  it("no client selected", async () => {
    mockClientState = { activeClientId: null, isInitialized: true };
    vi.mocked(useCampaigns).mockReturnValue({ data: undefined, isLoading: false } as ReturnType<typeof useCampaigns>);
    const { container } = renderPage();
    expect(screen.getByText("No client selected.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });
});
