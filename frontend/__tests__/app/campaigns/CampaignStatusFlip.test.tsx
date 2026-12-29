import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { ApprovalGateClient } from "@/app/(app)/campaigns/[id]/ApprovalGateClient";
import { MediaTray } from "@/components/campaigns/MediaTray";
import { campaignsApi } from "@/lib/api";
import type { Campaign, CampaignPostFormatState } from "@/lib/types";

// The real posts list and publish bar, so a server status flip is followed
// end to end: the badge, the act alert and the bar (s24, D5).
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    campaignsApi: {
      ...actual.campaignsApi,
      get: vi.fn(),
      patch: vi.fn(),
      getPostFormats: vi.fn(),
      setPostFormat: vi.fn(),
      setPostInclusion: vi.fn(),
    },
    publishingApi: { ...actual.publishingApi, listConnections: vi.fn().mockResolvedValue({ items: [] }) },
    clientsApi: { ...actual.clientsApi, get: vi.fn().mockResolvedValue({ id: "client-1", name: "Acme" }) },
    fetchAPI: vi.fn().mockResolvedValue({ items: [{ platform: "x", connected: true }, { platform: "linkedin", connected: true }] }),
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
}));
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({ addToast: vi.fn(), settleToasts: vi.fn(), showUpgradePrompt: vi.fn() }),
}));
vi.mock("@/lib/stores/useClientStore", () => ({ useClientStore: () => undefined }));
vi.mock("@/components/campaigns/MediaTray", () => ({ MediaTray: vi.fn(() => null) }));
vi.mock("@/components/campaigns/VideoPublishStatus", () => ({ VideoPublishStatus: () => null }));

function leg(platform: string, extra: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform,
    post_format: "feed",
    available_formats: platform === "x" ? ["feed", "thread", "poll"] : ["feed"],
    publishable_formats: platform === "x" ? ["feed", "thread", "poll"] : ["feed"],
    locked: false,
    status: "pending",
    media_refs: [],
    included: true,
    validation: { valid: true, messages: [] },
    ...extra,
  } as CampaignPostFormatState;
}

function makeCampaign(overrides: Partial<Campaign> = {}): Campaign {
  return {
    id: "camp-1",
    client_id: "client-1",
    brain_dump: "notes",
    blog_html: null,
    campaign_type: "social_only",
    x_post: "An X post",
    linkedin_post: "A LinkedIn post",
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    image_url: null,
    image_alt: null,
    image_regen_count: 0,
    voice_score: null,
    status: "approved",
    generation_job_status: null,
    roadmap_id: null,
    scheduled_at: null,
    publish_job: null,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "2026-07-01T10:00:00Z",
    ...overrides,
  } as Campaign;
}

function renderPage(campaign = makeCampaign()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ApprovalGateClient campaign={campaign} />
    </QueryClientProvider>,
  );
}

const badge = () => screen.getByRole("banner").querySelector("[data-family]");

describe("Every server status flip reaches the whole page (s24)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [leg("x"), leg("linkedin")] } as never);
  });

  it("follows a format switch that sent the Campaign back to review", async () => {
    vi.mocked(campaignsApi.setPostFormat).mockResolvedValue(
      leg("x", { post_format: "thread", campaign_status: "pending_approval" }) as never,
    );
    renderPage();
    expect(badge()).toHaveTextContent("Approved");
    const card = await screen.findByRole("region", { name: "X" });
    fireEvent.click(await within(card).findByRole("radio", { name: "Thread" }));
    await waitFor(() => expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "x", "thread"));
    expect(await screen.findByText("You changed the X post, so this Campaign needs review again.")).toBeInTheDocument();
    expect(badge()).toHaveTextContent("Needs review");
    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("follows a Remove that sent the Campaign back to review", async () => {
    vi.mocked(campaignsApi.setPostInclusion).mockResolvedValue(
      leg("linkedin", { included: false, campaign_status: "pending_approval" }) as never,
    );
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Options for the LinkedIn post" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Remove from Campaign/ }));
    await waitFor(() => expect(campaignsApi.setPostInclusion).toHaveBeenCalledWith("camp-1", "linkedin", false));
    expect(
      await screen.findByText("You changed the LinkedIn post, so this Campaign needs review again."),
    ).toBeInTheDocument();
    expect(badge()).toHaveTextContent("Needs review");
    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("reads the Campaign after a tray change whose answer has no status, and names the media", async () => {
    vi.mocked(campaignsApi.get).mockResolvedValue(makeCampaign({ status: "pending_approval" }) as never);
    renderPage();
    const trayProps = vi.mocked(MediaTray).mock.calls.at(-1)![0];
    trayProps.onCampaignChanged?.(null);
    await waitFor(() => expect(campaignsApi.get).toHaveBeenCalledWith("camp-1"));
    expect(await screen.findByText("You changed the media, so this Campaign needs review again.")).toBeInTheDocument();
    expect(badge()).toHaveTextContent("Needs review");
  });

  it("keeps a scheduled Campaign's tray editable; it locks only while publishing", () => {
    const at = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000).toISOString();
    renderPage(makeCampaign({ scheduled_at: at }));
    expect(vi.mocked(MediaTray).mock.calls.at(-1)![0]).toMatchObject({ readOnly: false, altEditable: true });
  });

  it("adopts Needs review and Approved from a refreshed Campaign", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <ApprovalGateClient campaign={makeCampaign()} />
      </QueryClientProvider>,
    );
    rerender(
      <QueryClientProvider client={qc}>
        <ApprovalGateClient campaign={makeCampaign({ status: "pending_approval" })} />
      </QueryClientProvider>,
    );
    expect(badge()).toHaveTextContent("Needs review");
    rerender(
      <QueryClientProvider client={qc}>
        <ApprovalGateClient campaign={makeCampaign({ status: "approved" })} />
      </QueryClientProvider>,
    );
    expect(badge()).toHaveTextContent("Approved");
  });
});
