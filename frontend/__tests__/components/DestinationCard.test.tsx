import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { DestinationCard } from "@/components/campaigns/DestinationCard";
import { DestinationCardHeader } from "@/components/campaigns/DestinationCardHeader";
import { SocialPostEditors } from "@/components/campaigns/SocialPostEditors";
import { campaignsApi, campaignVideosApi, publishingApi } from "@/lib/api";
import type { CampaignPostFormatState } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    patch: vi.fn(),
    getPostFormats: vi.fn(),
    setPostFormat: vi.fn(),
    setPostInclusion: vi.fn(),
  },
  campaignVideosApi: { list: vi.fn() },
  publishingApi: { listConnections: vi.fn() },
  APIError: class APIError extends Error {},
}));

const mockRefresh = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: mockRefresh, push: vi.fn(), replace: vi.fn() }),
}));

const mockAddToast = vi.fn();
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({ addToast: mockAddToast, settleToasts: vi.fn() }),
}));
vi.mock("@/components/campaigns/VideoFormatPreview", () => ({ VideoFormatPreview: () => <div /> }));
vi.mock("@/components/campaigns/MediaFormatPreview", () => ({ MediaFormatPreview: () => <div /> }));
vi.mock("@/components/campaigns/DestinationCardMedia", async () => {
  const { createContext } = await import("react");
  return { PostMediaSavedContext: createContext(null), DestinationCardMedia: () => <div data-testid="card-media" /> };
});
vi.mock("@/components/campaigns/VideoPublishStatus", () => ({ VideoPublishStatus: () => null }));

const reelLimits = {
  label: "Instagram Reel",
  containers: [],
  container_summary: "",
  video_codecs: [],
  audio_codecs: [],
  min_duration_seconds: 3,
  max_duration_seconds: 900,
  min_bytes: null,
  max_bytes: null,
  min_aspect_ratio: null,
  max_aspect_ratio: null,
  recommended_aspect_ratio: null,
  min_width: null,
  max_width: null,
  min_height: null,
  max_height: null,
  min_frame_rate: null,
  max_frame_rate: null,
  complete: true,
  summary: [],
};

const CAMPAIGN_ID = "44444444-5555-4666-8777-888888888888";

function instagram(extra: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "feed",
    available_formats: ["feed", "carousel", "story", "reel"],
    publishable_formats: ["feed", "carousel", "story", "reel"],
    locked: false,
    status: "pending",
    media_refs: [],
    included: true,
    format_limits: [
      { post_format: "feed" },
      { post_format: "carousel", media_limits: { min_items: 2, max_items: 10 } },
      { post_format: "story", media_limits: { min_items: 1, max_items: 1 }, video_limits: { ...reelLimits, max_duration_seconds: 60 } },
      { post_format: "reel", video_limits: reelLimits },
    ],
    ...extra,
  };
}

function withQueryClient(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{ui}</QueryClientProvider>;
}

describe("DestinationCard (s20)", () => {
  const base = {
    platform: "instagram" as const,
    status: { key: "needs_review" },
    readOnly: false,
    onSelectFormat: vi.fn(),
    onSetIncluded: vi.fn(),
  };

  it("is a section labelled by the platform name, with the account and status", () => {
    render(<DestinationCard {...base} formatState={instagram()} account="acme.studio" />);
    const card = screen.getByRole("region", { name: "Instagram" });
    expect(card).toHaveAttribute("data-social-section", "instagram");
    expect(within(card).getByText("acme.studio")).toBeInTheDocument();
    expect(within(card).getByText("Needs review")).toBeInTheDocument();
  });

  it("shows a removed platform collapsed, with Add", () => {
    const onSetIncluded = vi.fn();
    render(
      <DestinationCard
        {...base}
        onSetIncluded={onSetIncluded}
        status={{ key: "not_included" }}
        formatState={instagram({ included: false })}
      >
        <p>body</p>
      </DestinationCard>,
    );
    expect(screen.getByText("Not included")).toBeInTheDocument();
    expect(screen.getByText("Not in this Campaign.")).toBeInTheDocument();
    expect(screen.queryByText("body")).toBeNull();
    expect(screen.queryByRole("radiogroup")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add Instagram" }));
    expect(onSetIncluded).toHaveBeenCalledWith(true);
  });

  it("puts a failed post's alert at the top of the body, above the format (s23), in the problem tone", () => {
    render(
      <DestinationCard
        {...base}
        status={{ key: "failed" }}
        formatState={instagram()}
        alert={<p>Instagram refused the video.</p>}
      />,
    );
    const card = screen.getByRole("region", { name: "Instagram" });
    const alert = within(card).getByText("Instagram refused the video.");
    const format = within(card).getByRole("radiogroup");
    expect(alert.compareDocumentPosition(format) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card).toHaveClass("border-danger");
  });

  it("shows the alert of a removed platform above Not in this Campaign", () => {
    render(
      <DestinationCard
        {...base}
        status={{ key: "not_included" }}
        formatState={instagram({ included: false })}
        alert={<p>Is this post live on Instagram?</p>}
      />,
    );
    const alert = screen.getByText("Is this post live on Instagram?");
    const line = screen.getByText("Not in this Campaign.");
    expect(alert.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("offers Remove from Campaign in the card menu", () => {
    const onSetIncluded = vi.fn();
    render(<DestinationCard {...base} onSetIncluded={onSetIncluded} formatState={instagram()} />);
    fireEvent.click(screen.getByRole("button", { name: "Options for the Instagram post" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Remove from Campaign/ }));
    expect(onSetIncluded).toHaveBeenCalledWith(false);
  });

  it("shows the Reel hint from the backend limit", () => {
    render(<DestinationCard {...base} formatState={instagram({ post_format: "reel" })} />);
    expect(screen.getByText("A vertical video, up to 15 minutes.")).toBeInTheDocument();
  });

  it("locks the format while the video is processing, with the reason", () => {
    const onSelectFormat = vi.fn();
    render(
      <DestinationCard
        {...base}
        onSelectFormat={onSelectFormat}
        videoProcessing
        formatState={instagram({ post_format: "reel" })}
      />,
    );
    const group = screen.getByRole("radiogroup", { name: "Format for Instagram" });
    const carousel = within(group).getByRole("radio", { name: "Carousel" });
    expect(carousel).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(carousel);
    expect(onSelectFormat).not.toHaveBeenCalled();
    expect(screen.getByText("Format is locked while the video is processing.")).toBeInTheDocument();
  });

  it("names the pending Add or Remove and holds Add on every card while it saves", () => {
    render(
      <DestinationCard
        {...base}
        status={{ key: "not_included" }}
        formatState={instagram({ included: false })}
        inclusionBusyReason="Removing Facebook."
      />,
    );
    const add = screen.getByRole("button", { name: "Add Instagram" });
    expect(add).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("Removing Facebook.")).toBeInTheDocument();
  });

  it("is read-only once published: no format choice and no menu", () => {
    render(
      <DestinationCard {...base} status={{ key: "published" }} formatState={instagram({ locked: true, status: "published" })} />,
    );
    expect(screen.queryByRole("radiogroup")).toBeNull();
    expect(screen.queryByRole("button", { name: /Options for/ })).toBeNull();
    expect(screen.getByText("Format:")).toBeInTheDocument();
  });
});

describe("SocialPostEditors destination cards (s20)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ items: [], upload_limits: {}, formats: [] } as never);
    vi.mocked(publishingApi.listConnections).mockResolvedValue({
      items: [{ platform: "instagram", connected: true, account_identifier: "acme.studio" }],
    } as never);
    Object.defineProperty(globalThis, "CSS", {
      value: { supports: vi.fn().mockReturnValue(false) },
      writable: true,
      configurable: true,
    });
  });

  function renderEditors() {
    return render(
      withQueryClient(
        <SocialPostEditors
          campaignId={CAMPAIGN_ID}
          clientId="client-1"
          initialXPost=""
          initialLinkedInPost=""
          campaignStatus={{ key: "needs_review" }}
        />,
      ),
    );
  }

  it("shows a connected platform not in the Campaign as Not included with Add Instagram", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram({ included: false })] } as never);
    renderEditors();
    const card = await screen.findByRole("region", { name: "Instagram" });
    expect(within(card).getByText("Not included")).toBeInTheDocument();
    expect(within(card).getByText("Not in this Campaign.")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Add Instagram" })).toBeInTheDocument();
    expect(await within(card).findByText("acme.studio")).toBeInTheDocument();
  });

  it("adds the platform through the inclusion endpoint and expands without a reload", async () => {
    vi.mocked(campaignsApi.getPostFormats)
      .mockResolvedValueOnce({ posts: [instagram({ included: false })] } as never)
      .mockResolvedValue({ posts: [instagram()] } as never);
    vi.mocked(campaignsApi.setPostInclusion).mockResolvedValue(instagram() as never);
    renderEditors();
    fireEvent.click(await screen.findByRole("button", { name: "Add Instagram" }));
    await waitFor(() => expect(campaignsApi.setPostInclusion).toHaveBeenCalledWith(CAMPAIGN_ID, "instagram", true));
    expect(await screen.findByRole("radiogroup", { name: "Format for Instagram" })).toBeInTheDocument();
    expect(screen.queryByText("Not in this Campaign.")).toBeNull();
  });

  it("shows the API message when Add is refused", async () => {
    const { APIError } = await import("@/lib/api");
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram({ included: false })] } as never);
    vi.mocked(campaignsApi.setPostInclusion).mockRejectedValue(new (APIError as unknown as new (m: string) => Error)("This Campaign is being published."));
    renderEditors();
    fireEvent.click(await screen.findByRole("button", { name: "Add Instagram" }));
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("This Campaign is being published.", "error", expect.anything()));
  });

  it("removes the platform and collapses the card", async () => {
    vi.mocked(campaignsApi.getPostFormats)
      .mockResolvedValueOnce({ posts: [instagram()] } as never)
      .mockResolvedValue({ posts: [instagram({ included: false })] } as never);
    vi.mocked(campaignsApi.setPostInclusion).mockResolvedValue(instagram({ included: false }) as never);
    renderEditors();
    fireEvent.click(await screen.findByRole("button", { name: "Options for the Instagram post" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Remove from Campaign/ }));
    await waitFor(() => expect(campaignsApi.setPostInclusion).toHaveBeenCalledWith(CAMPAIGN_ID, "instagram", false));
    expect(await screen.findByText("Not in this Campaign.")).toBeInTheDocument();
  });

  it("gives unconnected platforms no card and one Connect line", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [
        { platform: "x", post_format: "feed", available_formats: ["feed"], locked: false },
        { platform: "linkedin", post_format: "feed", available_formats: ["feed"], locked: false },
        instagram(),
      ],
    } as never);
    renderEditors();
    await screen.findByRole("region", { name: "Instagram" });
    expect(document.querySelector('[data-social-section="facebook"]')).toBeNull();
    expect(document.querySelector('[data-social-section="threads"]')).toBeNull();
    const link = screen.getByRole("link", { name: "Connect" });
    expect(link).toHaveAttribute(
      "href",
      `/clients/client-1/connections?return_to=campaign&campaign_id=${CAMPAIGN_ID}`,
    );
    expect(link.parentElement).toHaveTextContent("Connect Facebook or Threads to post there.");
  });

  it("locks the format while the post's video is processing", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [{ id: "vid-1", status: "pending", url: "", filename: null, created_at: "", expires_at: null, metadata: null, fits: [] }],
      upload_limits: {},
      formats: [],
    } as never);
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [instagram({ post_format: "reel", media_refs: ["vid-1"] })],
    } as never);
    renderEditors();
    expect(await screen.findByText("Format is locked while the video is processing.")).toBeInTheDocument();
    const card = screen.getByRole("region", { name: "Instagram" });
    expect(within(card).getByText("Processing video")).toBeInTheDocument();
  });

  it("refreshes the page and the Campaign after an Add", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram({ included: false })] } as never);
    vi.mocked(campaignsApi.setPostInclusion).mockResolvedValue(instagram() as never);
    renderEditors();
    fireEvent.click(await screen.findByRole("button", { name: "Add Instagram" }));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
  });

  it("shows the API message when a scheduled Campaign would lose its last platform", async () => {
    const { APIError } = await import("@/lib/api");
    const message = "This Campaign is scheduled. Keep at least one of its platforms, or cancel the schedule first.";
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram()] } as never);
    vi.mocked(campaignsApi.setPostInclusion).mockRejectedValue(new (APIError as unknown as new (m: string) => Error)(message));
    renderEditors();
    fireEvent.click(await screen.findByRole("button", { name: "Options for the Instagram post" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Remove from Campaign/ }));
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(message, "error", expect.anything()));
  });

  it("asks before a format switch drops the card's unsaved edits", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [instagram({ post_format: "carousel", content: { caption: "saved" } })],
    } as never);
    vi.mocked(campaignsApi.setPostFormat).mockResolvedValue({ job_id: null } as never);
    renderEditors();
    const card = await screen.findByRole("region", { name: "Instagram" });
    fireEvent.change(within(card).getByLabelText("Post text"), { target: { value: "edited" } });
    fireEvent.click(within(card).getByRole("radio", { name: "Reel" }));
    expect(await screen.findByText("Switch format and drop the unsaved Instagram edits?")).toBeInTheDocument();
    expect(campaignsApi.setPostFormat).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByText("Switch format and drop the unsaved Instagram edits?")).toBeNull());
    expect(campaignsApi.setPostFormat).not.toHaveBeenCalled();
    fireEvent.click(within(card).getByRole("radio", { name: "Reel" }));
    fireEvent.click(await screen.findByRole("button", { name: "Switch format" }));
    await waitFor(() => expect(campaignsApi.setPostFormat).toHaveBeenCalledWith(CAMPAIGN_ID, "instagram", "reel"));
  });

  it("holds Add and Remove on every card while one inclusion saves, naming it", async () => {
    const facebook = instagram({ platform: "facebook_page", available_formats: ["feed"], publishable_formats: ["feed"] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram({ included: false }), facebook] } as never);
    vi.mocked(campaignsApi.setPostInclusion).mockReturnValue(new Promise(() => undefined) as never);
    renderEditors();
    fireEvent.click(await screen.findByRole("button", { name: "Options for the Facebook post" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Remove from Campaign/ }));
    const card = screen.getByRole("region", { name: "Instagram" });
    await waitFor(() => expect(within(card).getByRole("button", { name: "Add Instagram" })).toHaveAttribute("aria-disabled", "true"));
    expect(within(card).getByText("Removing Facebook.")).toBeInTheDocument();
  });

  it("marks only the switching card's format as saving", async () => {
    const facebook = instagram({ platform: "facebook_page" });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram(), facebook] } as never);
    vi.mocked(campaignsApi.setPostFormat).mockReturnValue(new Promise(() => undefined) as never);
    renderEditors();
    const ig = await screen.findByRole("region", { name: "Instagram" });
    fireEvent.click(within(ig).getByRole("radio", { name: "Carousel" }));
    await waitFor(() => expect(within(ig).getByText("Saving the format.")).toBeInTheDocument());
    const fb = screen.getByRole("region", { name: "Facebook" });
    expect(within(fb).queryByText("Saving the format.")).toBeNull();
    expect(within(fb).getByRole("radio", { name: "Carousel" })).not.toHaveAttribute("aria-disabled", "true");
  });

  it("passes the Campaign status of a format switch and of a Remove up to the page (s24)", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram({ post_format: "carousel" })] } as never);
    vi.mocked(campaignsApi.setPostFormat).mockResolvedValue({ job_id: null, campaign_status: "pending_approval" } as never);
    vi.mocked(campaignsApi.setPostInclusion).mockResolvedValue(
      instagram({ included: false, campaign_status: "pending_approval" }) as never,
    );
    const onPostSaved = vi.fn();
    render(
      withQueryClient(
        <SocialPostEditors
          campaignId={CAMPAIGN_ID}
          clientId="client-1"
          initialXPost=""
          initialLinkedInPost=""
          campaignStatus={{ key: "approved" }}
          onPostSaved={onPostSaved}
        />,
      ),
    );
    const card = await screen.findByRole("region", { name: "Instagram" });
    fireEvent.click(within(card).getByRole("radio", { name: "Reel" }));
    await waitFor(() => expect(onPostSaved).toHaveBeenCalledWith("instagram", "pending_approval"));
    onPostSaved.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Options for the Instagram post" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Remove from Campaign/ }));
    await waitFor(() => expect(onPostSaved).toHaveBeenCalledWith("instagram", "pending_approval"));
  });

  it("switches at once when the card has no unsaved edits", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [instagram({ post_format: "carousel" })] } as never);
    vi.mocked(campaignsApi.setPostFormat).mockResolvedValue({ job_id: null } as never);
    renderEditors();
    const card = await screen.findByRole("region", { name: "Instagram" });
    fireEvent.click(within(card).getByRole("radio", { name: "Reel" }));
    await waitFor(() => expect(campaignsApi.setPostFormat).toHaveBeenCalledWith(CAMPAIGN_ID, "instagram", "reel"));
    expect(screen.queryByText(/drop the unsaved/)).toBeNull();
  });
});

describe("the card header on a phone (Story 36-8b)", () => {
  it("puts a long status under the name, and keeps the menu beside both", () => {
    render(
      <DestinationCardHeader
        platform="instagram"
        name="Instagram"
        headingId="h"
        status={{ key: "scheduled", detail: "Wed 30 Dec 2026, 9:00 AM" }}
        onRemove={vi.fn()}
      />,
    );
    const block = screen.getByRole("heading", { name: "Instagram" }).parentElement?.parentElement as HTMLElement;
    expect(block).toHaveClass("flex-col", "sm:flex-row");
    const badge = block.querySelector("[data-family]") as HTMLElement;
    expect(badge).toHaveTextContent("Wed 30 Dec 2026, 9:00 AM");
    expect(badge).toHaveClass("max-sm:whitespace-normal", "max-sm:max-w-full");
    expect(block).not.toContainElement(screen.getByRole("button", { name: "Options for the Instagram post" }));
  });
});
