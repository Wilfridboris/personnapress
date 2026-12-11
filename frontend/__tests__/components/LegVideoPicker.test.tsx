import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { LegVideoPicker } from "@/components/campaigns/LegVideoPicker";
import { campaignMediaApi, campaignVideosApi } from "@/lib/api";
import { isSingleVideoPostFormat } from "@/lib/types";
import type { CampaignPostFormatState, VideoAsset } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignVideosApi: { list: vi.fn() },
  campaignMediaApi: { setSelection: vi.fn() },
  APIError: class APIError extends Error {
    status: number;
    constructor(message: string, _code = "", status = 0) {
      super(message);
      this.status = status;
    }
  },
}));

function video(id: string, fits: boolean, messages: string[] = []): VideoAsset {
  return {
    id,
    status: "ready",
    url: `https://store.example/${id}.mp4`,
    filename: `${id}.mp4`,
    created_at: "2026-11-30T00:00:00Z",
    expires_at: null,
    metadata: {
      duration_seconds: 30,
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
    fits: [{ platform: "instagram", post_format: "reel", label: "Instagram Reel", fits, messages, blocker: null }],
  };
}

function leg(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "reel",
    available_formats: ["feed", "carousel", "story", "reel"],
    locked: false,
    content: { caption: "Saved caption", share_to_feed: true },
    media_refs: ["v1"],
    validation: { valid: true, messages: [] },
    ...overrides,
  } as CampaignPostFormatState;
}

function renderPicker(state: CampaignPostFormatState, readOnly = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return render(
    <LegVideoPicker campaignId="c1" platform="instagram" platformLabel="Instagram" formatState={state} readOnly={readOnly} />,
    { wrapper },
  );
}

describe("LegVideoPicker (Story 29.4)", () => {
  beforeEach(() => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [video("v1", true), video("v2", false, ["This video is 20 minutes long. Instagram Reels can be at most 15 minutes long."])],
      upload_limits: {} as never,
      formats: [],
    });
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(leg());
  });

  it("knows which formats take one video", () => {
    expect(isSingleVideoPostFormat("reel")).toBe(true);
    expect(isSingleVideoPostFormat("story")).toBe(false);
  });

  it("lists the ready videos with their fit for this format and saves a choice", async () => {
    renderPicker(leg());
    const first = await screen.findByRole("radio", { name: /v1\.mp4/ });
    expect(first).toBeChecked();
    expect(screen.getByText("Fits this Instagram Reel.")).toBeInTheDocument();
    expect(screen.getByText("Does not fit this Instagram Reel.")).toBeInTheDocument();
    expect(screen.getByText(/can be at most 15 minutes long/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: /v2\.mp4/ }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", { items: [{ media_item_id: "v2" }] }),
    );
  });

  it("saves the post text and the Feed choice with the current video", async () => {
    renderPicker(leg());
    await screen.findByRole("radio", { name: /v1\.mp4/ });
    const save = screen.getByRole("button", { name: "Save post text" });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Post text"), { target: { value: "New words" } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", {
        items: [{ media_item_id: "v1" }],
        caption: "New words",
      }),
    );
    fireEvent.click(screen.getByRole("checkbox", { name: /Also show this Reel in the Instagram Feed/ }));
    // The mocked leg still holds the old caption, so the Feed choice carries the
    // typed text with it (Story 29.11: a choice never drops typed text).
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", {
        items: [{ media_item_id: "v1" }],
        caption: "New words",
        share_to_feed: false,
      }),
    );
  });

  it("saves typed post text on blur and warns before leaving with unsaved text (Story 29.11)", async () => {
    renderPicker(leg());
    await screen.findByRole("radio", { name: /v1\.mp4/ });
    vi.mocked(campaignMediaApi.setSelection).mockClear();
    const field = screen.getByLabelText("Post text");
    fireEvent.change(field, { target: { value: "Typed then left" } });
    const unload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);
    // Moving to the Save button leaves the save to the button.
    fireEvent.blur(field, { relatedTarget: screen.getByRole("button", { name: "Save post text" }) });
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
    fireEvent.blur(field);
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", {
        items: [{ media_item_id: "v1" }],
        caption: "Typed then left",
      }),
    );
    // A video choice made with unsaved text sends the text with it.
    vi.mocked(campaignMediaApi.setSelection).mockClear();
    fireEvent.change(field, { target: { value: "Changed again" } });
    fireEvent.blur(field, { relatedTarget: screen.getByRole("radio", { name: /v2\.mp4/ }) });
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("radio", { name: /v2\.mp4/ }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", {
        items: [{ media_item_id: "v2" }],
        caption: "Changed again",
      }),
    );
    // An unchanged caption is not saved again on blur.
    vi.mocked(campaignMediaApi.setSelection).mockClear();
    fireEvent.change(field, { target: { value: "Saved caption" } });
    fireEvent.blur(field);
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
  });

  it("shows plain checks from the API and a save error", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(new Error("boom"));
    renderPicker(leg({ validation: { valid: false, messages: ["An Instagram Reel needs exactly one video."] } }));
    expect(screen.getByText("An Instagram Reel needs exactly one video.")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("radio", { name: /v2\.mp4/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The video choice could not be saved. Try again.");
  });

  it("is read-only at the Approval Gate", async () => {
    renderPicker(leg({ content: { caption: "Final words", share_to_feed: false } }), true);
    expect(await screen.findByText("v1.mp4")).toBeInTheDocument();
    expect(screen.getByText("Final words")).toBeInTheDocument();
    expect(screen.getByText("Shown in the Reels tab only.")).toBeInTheDocument();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save post text" })).toBeNull();
  });

  it("never resends a chosen video that is gone and says so", async () => {
    renderPicker(leg({ media_refs: ["removed"] }));
    expect(await screen.findByText(/The video chosen for this Instagram Reel is no longer available/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Post text"), { target: { value: "Edited" } });
    fireEvent.click(screen.getByRole("button", { name: "Save post text" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "instagram", { items: [], caption: "Edited" }),
    );
  });

  it("blocks saving post text over the limit", async () => {
    renderPicker(leg());
    await screen.findByRole("radio", { name: /v1\.mp4/ });
    fireEvent.change(screen.getByLabelText("Post text"), { target: { value: "a".repeat(2201) } });
    expect(screen.getByRole("button", { name: "Save post text" })).toBeDisabled();
    expect(screen.getByText(/over the limit, shorten it to save/)).toBeInTheDocument();
  });

  it("hides the Feed choice for a leg without it", async () => {
    renderPicker(leg({ content: { caption: "x" } }));
    await screen.findByRole("radio", { name: /v1\.mp4/ });
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("says so when no video is ready", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ items: [], upload_limits: {} as never, formats: [] });
    renderPicker(leg({ media_refs: [] }));
    expect(
      await screen.findByText("No video is ready yet. Upload one in Media, then choose it here."),
    ).toBeInTheDocument();
  });

  it("points uploads and replacements at the Media tray (s18)", async () => {
    renderPicker(leg());
    await screen.findByRole("radio", { name: /v1\.mp4/ });
    expect(
      screen.getByText("Choose one of the campaign videos. Upload or replace videos in Media."),
    ).toBeInTheDocument();
  });
});

describe("LegVideoPicker for a Facebook Reel (Story 29.6)", () => {
  function fbVideo(id: string): VideoAsset {
    const base = video(id, true);
    return {
      ...base,
      fits: [{ platform: "facebook_page", post_format: "reel", label: "Facebook Reels", fits: true, messages: [], blocker: null }],
    };
  }

  function fbLeg(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
    return leg({
      platform: "facebook_page",
      available_formats: ["feed", "story", "reel"],
      content: { caption: "Facebook words", share_to_feed: true },
      ...overrides,
    });
  }

  function renderFacebook(state: CampaignPostFormatState, readOnly = false) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(
      <LegVideoPicker
        campaignId="c1"
        platform="facebook_page"
        platformLabel="Facebook"
        formatState={state}
        readOnly={readOnly}
        withFeedChoice={false}
      />,
      { wrapper },
    );
  }

  beforeEach(() => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [fbVideo("v1"), fbVideo("v2")],
      upload_limits: {} as never,
      formats: [],
    });
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(fbLeg());
  });

  it("shows the fit for the Facebook Reel, the post text, and no Feed choice", async () => {
    const { container } = renderFacebook(fbLeg());
    expect(await screen.findByRole("radio", { name: /v1\.mp4/ })).toBeChecked();
    expect(screen.getAllByText("Fits this Facebook Reel.")).toHaveLength(2);
    expect(screen.getByText("Video for this Facebook Reel")).toBeInTheDocument();
    expect(screen.getByLabelText("Post text")).toHaveValue("Facebook words");
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(container.querySelector('[data-leg-video="facebook_page"]')).not.toBeNull();
  });

  it("saves a video choice and the post text without a Feed choice", async () => {
    renderFacebook(fbLeg());
    await screen.findByRole("radio", { name: /v1\.mp4/ });
    fireEvent.click(screen.getByRole("radio", { name: /v2\.mp4/ }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "facebook_page", { items: [{ media_item_id: "v2" }] }),
    );
    fireEvent.change(screen.getByLabelText("Post text"), { target: { value: "New words" } });
    fireEvent.click(screen.getByRole("button", { name: "Save post text" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "facebook_page", {
        items: [{ media_item_id: "v1" }],
        caption: "New words",
      }),
    );
  });

  it("is read-only at the Approval Gate", async () => {
    renderFacebook(fbLeg(), true);
    expect(await screen.findByText("v1.mp4")).toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save post text" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByText("Facebook words")).toBeInTheDocument();
  });
});

describe("LegVideoPicker for an X Video post (Story 29.8)", () => {
  function xLeg(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
    return leg({
      platform: "x",
      post_format: "video",
      available_formats: ["feed", "poll", "thread", "multi_image", "video"],
      content: { caption: "X words", share_to_feed: true },
      ...overrides,
    });
  }

  function renderX(state: CampaignPostFormatState, readOnly = false) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    return render(
      <LegVideoPicker
        campaignId="c1"
        platform="x"
        platformLabel="X"
        formatState={state}
        readOnly={readOnly}
        withFeedChoice={false}
        captionLabel="Post text"
      />,
      { wrapper },
    );
  }

  beforeEach(() => {
    const base = video("v1", true);
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [{ ...base, fits: [{ platform: "x", post_format: "video", label: "X videos", fits: true, messages: [], blocker: null }] }],
      upload_limits: {} as never,
      formats: [],
    });
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(xLeg());
  });

  it("knows the X video format takes one video", () => {
    expect(isSingleVideoPostFormat("video")).toBe(true);
  });

  it("labels the text as the post text, counts it the X way, and has no Feed choice", async () => {
    const { container } = renderX(xLeg());
    expect(await screen.findByRole("radio", { name: /v1\.mp4/ })).toBeChecked();
    expect(screen.getByLabelText("Post text")).toHaveValue("X words");
    expect(screen.getByText("7 / 280")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(container.querySelector('[data-leg-video="x"]')).not.toBeNull();

    fireEvent.change(screen.getByLabelText("Post text"), { target: { value: "New X words" } });
    fireEvent.click(screen.getByRole("button", { name: "Save post text" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("c1", "x", {
        items: [{ media_item_id: "v1" }],
        caption: "New X words",
      }),
    );
  });

  it("blocks saving post text over the X limit", async () => {
    renderX(xLeg());
    await screen.findByRole("radio", { name: /v1\.mp4/ });
    fireEvent.change(screen.getByLabelText("Post text"), { target: { value: "a".repeat(281) } });
    expect(screen.getByRole("button", { name: "Save post text" })).toBeDisabled();
  });

  it("is read-only at the Approval Gate", async () => {
    renderX(xLeg(), true);
    expect(await screen.findByText("v1.mp4")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save post text" })).not.toBeInTheDocument();
    expect(screen.getByText("X words")).toBeInTheDocument();
  });

  it('announces the caption limit at thresholds only, and the gone line as a status (Epic 29 retro FN-9)', async () => {
    renderPicker(leg({ media_refs: ['removed'] }));
    const gone = await screen.findByText(/is no longer available/);
    expect(gone.closest('[role="status"]')).not.toBeNull();
    const describedBy = screen.getByLabelText("Post text").getAttribute("aria-describedby") ?? "";
    const counter = document.getElementById(describedBy);
    expect(counter).not.toBeNull();
    expect(counter).not.toHaveAttribute("aria-live");
    const threshold = document.querySelector('[data-caption-threshold]');
    expect(threshold).toHaveAttribute('aria-live', 'polite');
    expect(threshold).toHaveTextContent('');
  });
});
