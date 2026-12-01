import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { StoryMediaChooser } from "@/components/campaigns/StoryMediaChooser";
import { campaignMediaApi, campaignVideosApi } from "@/lib/api";
import { takesImageOrVideo } from "@/lib/types";
import type { CampaignPostFormatState, VideoAsset } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignVideosApi: { list: vi.fn() },
  campaignMediaApi: { setSelection: vi.fn(), list: vi.fn() },
  APIError: class APIError extends Error {},
}));

// The image side keeps its own 28.6 tests; here it only shows what it receives.
vi.mock("@/components/campaigns/MediaItemsManager", () => ({
  MediaItemsManager: ({ formatState }: { formatState: CampaignPostFormatState }) => (
    <div data-testid="image-manager">image refs: {(formatState.media_refs ?? []).join(",") || "none"}</div>
  ),
}));
vi.mock("@/components/campaigns/MediaFormatPreview", () => ({
  MediaFormatPreview: ({ checks }: { checks: string }) => <div data-testid="image-preview">preview {checks}</div>,
}));

function video(id: string): VideoAsset {
  return {
    id,
    status: "ready",
    url: `https://store.example/${id}.mp4`,
    filename: `${id}.mp4`,
    created_at: "2026-11-30T00:00:00Z",
    expires_at: null,
    metadata: {
      duration_seconds: 20,
      width: 1080,
      height: 1920,
      rotation: 0,
      container: "mp4",
      video_codec: "h264",
      audio_codec: "aac",
      frame_rate: 30,
      byte_size: 20_000_000,
      has_audio: true,
    },
    fits: [{ platform: "instagram", post_format: "story", label: "Instagram Story", fits: true, messages: [], blocker: null }],
  } as VideoAsset;
}

function storyLeg(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "story",
    available_formats: ["feed", "carousel", "story", "reel"],
    locked: false,
    content: { caption: "", slides: [{}] },
    media_refs: [],
    validation: { valid: true, messages: [] },
    video_limits: { summary: ["MP4 or MOV file", "Up to 100 MB", "3 seconds to 1 minute long"] },
    ...overrides,
  } as CampaignPostFormatState;
}

function renderChooser(state: CampaignPostFormatState, readOnly = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return render(
    <StoryMediaChooser campaignId="c1" platform="instagram" platformLabel="Instagram" formatState={state} readOnly={readOnly} />,
    { wrapper },
  );
}

describe("StoryMediaChooser (Story 29.5)", () => {
  beforeEach(() => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ items: [video("v1")], upload_limits: {} as never, formats: [] });
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(storyLeg());
  });

  it("knows which legs take an image or a video", () => {
    expect(takesImageOrVideo("instagram", "story")).toBe(true);
    expect(takesImageOrVideo("facebook_page", "story")).toBe(true);
    expect(takesImageOrVideo("facebook_page", "reel")).toBe(false);
    expect(takesImageOrVideo("instagram", "reel")).toBe(false);
  });

  it("opens on Image for an image Story and hides the video rules", async () => {
    renderChooser(storyLeg({ media_refs: ["img1"] }));
    const image = await screen.findByRole("radio", { name: "Image" });
    expect(image).toBeChecked();
    expect(screen.getByTestId("image-manager")).toHaveTextContent("image refs: img1");
    expect(screen.getByTestId("image-preview")).toBeInTheDocument();
    expect(screen.queryByText("MP4 or MOV file")).toBeNull();
    expect(screen.getByText(/one image or one video, with no caption/)).toBeInTheDocument();
  });

  it("opens on Video for a video Story, shows the rules and no caption", async () => {
    renderChooser(storyLeg({ media_refs: ["v1"] }));
    expect(await screen.findByRole("radio", { name: "Video" })).toBeChecked();
    expect(await screen.findByRole("radio", { name: /v1\.mp4/ })).toBeChecked();
    expect(screen.getByText("MP4 or MOV file")).toBeInTheDocument();
    expect(screen.getByText("Fits this Instagram Story.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Caption")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByRole("group", { name: "Media for this Instagram Story" })).toBeInTheDocument();
  });

  it("switching to Video and picking one replaces the image with an empty caption", async () => {
    renderChooser(storyLeg({ media_refs: ["img1"] }));
    fireEvent.click(await screen.findByRole("radio", { name: "Video" }));
    expect(screen.getByText(/Choosing a video replaces the image chosen now/)).toBeInTheDocument();
    // The rules show while a video is being chosen, so a misfit is seen first.
    expect(screen.getByText("MP4 or MOV file")).toBeInTheDocument();
    const pick = await screen.findByRole("radio", { name: /v1\.mp4/ });
    expect(pick).not.toBeChecked();
    fireEvent.click(pick);
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", {
        items: [{ media_item_id: "v1" }],
        caption: "",
      }),
    );
  });

  it("switching to Image hands the image manager no saved video, so a pick replaces it", async () => {
    renderChooser(storyLeg({ media_refs: ["v1"] }));
    fireEvent.click(await screen.findByRole("radio", { name: "Image" }));
    expect(screen.getByTestId("image-manager")).toHaveTextContent("image refs: none");
    expect(screen.queryByTestId("image-preview")).toBeNull();
    expect(screen.getByText(/Choosing an image replaces the video chosen now/)).toBeInTheDocument();
  });

  it("never shows a saved item as an image when the videos cannot load", async () => {
    vi.mocked(campaignVideosApi.list).mockRejectedValue(new Error("down"));
    renderChooser(storyLeg({ media_refs: ["v1"] }));
    expect(await screen.findByText(/The campaign videos could not load/)).toBeInTheDocument();
    expect(screen.queryByTestId("image-manager")).toBeNull();
    expect(screen.queryByTestId("image-preview")).toBeNull();
  });

  it("offers to remove leftover text on a video Story and sends no Feed choice", async () => {
    renderChooser(storyLeg({ media_refs: ["v1"], content: { caption: "Old words", slides: [{}] } }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove text" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", {
        items: [{ media_item_id: "v1" }],
        caption: "",
      }),
    );
  });

  it("follows the saved item again after it changes", async () => {
    const { rerender } = renderChooser(storyLeg({ media_refs: ["img1"] }));
    fireEvent.click(await screen.findByRole("radio", { name: "Video" }));
    expect(screen.getByRole("radio", { name: "Video" })).toBeChecked();
    rerender(
      <StoryMediaChooser
        campaignId="c1"
        platform="instagram"
        platformLabel="Instagram"
        formatState={storyLeg({ media_refs: ["img2"] })}
        readOnly={false}
      />,
    );
    expect(screen.getByRole("radio", { name: "Image" })).toBeChecked();
  });

  it("is read-only at the Approval Gate", async () => {
    renderChooser(storyLeg({ media_refs: ["v1"] }), true);
    // Story 29.11: the playable 9:16 preview stands alone, with no caption.
    const player = await screen.findByLabelText("Instagram Story video: v1.mp4");
    expect(player.tagName).toBe("VIDEO");
    expect(player.closest("[data-preview-frame='vertical']")).not.toBeNull();
    expect(screen.getByRole("region", { name: "Instagram Story preview" })).toBeInTheDocument();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByLabelText("Caption")).toBeNull();
  });

  it("shows the playable preview with a short verdict above the picker for a saved video (Story 29.11)", async () => {
    renderChooser(storyLeg({ media_refs: ["v1"] }), false);
    const player = await screen.findByLabelText("Instagram Story video: v1.mp4");
    const region = screen.getByRole("region", { name: "Instagram Story preview" });
    expect(region).toContainElement(player);
    // Summary: the hint above already says a Story shows no caption.
    expect(region.textContent).not.toMatch(/show no caption/);
    const picker = document.querySelector("[data-leg-video='instagram']") as HTMLElement;
    expect(region.compareDocumentPosition(picker) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("read-only image Story shows the full preview", async () => {
    renderChooser(storyLeg({ media_refs: ["img1"] }), true);
    expect(await screen.findByTestId("image-preview")).toHaveTextContent("preview full");
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("serves a Facebook Story with Facebook labels and no caption (Story 29.7)", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const fbVideo = { ...video("v1"), fits: [{ platform: "facebook_page", post_format: "story", label: "Facebook Story", fits: true, messages: [], blocker: null }] } as VideoAsset;
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ items: [fbVideo], upload_limits: {} as never, formats: [] });
    render(
      <QueryClientProvider client={client}>
        <StoryMediaChooser
          campaignId="c1"
          platform="facebook_page"
          platformLabel="Facebook"
          formatState={storyLeg({ platform: "facebook_page", available_formats: ["feed", "story", "reel"], media_refs: ["v1"] })}
          readOnly={false}
        />
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("group", { name: "Media for this Facebook Story" })).toBeInTheDocument();
    expect(await screen.findByText("Video rules for this Facebook Story")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Video" })).toBeChecked();
    expect(screen.queryByLabelText("Caption")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(document.querySelector('[data-story-media="facebook_page"]')).not.toBeNull();
  });

  it('shows a removed item as no longer available, never as an image (Epic 29 retro FN-9)', async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ items: [video('v1')], upload_limits: {} as never, formats: [] });
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [] } as never);
    renderChooser(storyLeg({ media_refs: ['gone'] }));
    const line = await screen.findByText(/The media chosen for this Instagram Story is no longer available/);
    expect(line).toHaveAttribute('role', 'status');
    expect(screen.getByTestId('image-manager')).toHaveTextContent('image refs: none');
  });
});
