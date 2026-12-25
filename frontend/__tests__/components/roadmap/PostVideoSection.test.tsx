import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { RoadmapCampaignSummary, VideoAsset } from "@/lib/types";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-1" }),
}));
vi.mock("@/lib/api", () => ({
  campaignsApi: { patch: vi.fn(), setPostFormat: vi.fn() },
  roadmapsApi: { uploadCampaignImage: vi.fn() },
  campaignMediaApi: { setSelection: vi.fn() },
  campaignVideosApi: { list: vi.fn() },
  APIError: class APIError extends Error {
    status: number;
    constructor(message: string, _code: string, status = 0) {
      super(message);
      this.status = status;
    }
  },
}));

// The shipped tray upload hook, observed: the test plays the server's part.
const trayUploads = vi.hoisted(() => ({
  options: null as null | { onUploaded?: (id: string, kind: "image" | "video") => void },
  addFiles: vi.fn(),
}));
vi.mock("@/hooks/useMediaTrayUploads", () => ({
  kindOfFile: (file: File) => (file.type.startsWith("video/") ? "video" : "image"),
  useMediaTrayUploads: (options: { onUploaded?: (id: string, kind: "image" | "video") => void }) => {
    trayUploads.options = options;
    return { uploads: [], addFiles: trayUploads.addFiles, cancel: vi.fn(), dismiss: vi.fn() };
  },
}));

import { PostEditPanel } from "@/components/roadmap/PostEditPanel";
import { KEEP_OPEN, PROCESSING_FAILED, WAIT_LIMIT_MS } from "@/components/roadmap/PostVideoSection";
import { campaignsApi, campaignMediaApi, campaignVideosApi, roadmapsApi, APIError } from "@/lib/api";

const setPostFormat = vi.mocked(campaignsApi.setPostFormat);
const setSelection = vi.mocked(campaignMediaApi.setSelection);
const listVideos = vi.mocked(campaignVideosApi.list);
const uploadImage = vi.mocked(roadmapsApi.uploadCampaignImage);

const VERTICAL = "Reels need a vertical video (9:16).";

function video(id: string, fits: boolean, extra: Partial<VideoAsset> = {}): VideoAsset {
  return {
    id,
    status: "ready",
    url: `https://v/${id}.mp4`,
    filename: `${id}.mp4`,
    created_at: "2026-12-01T00:00:00Z",
    expires_at: null,
    metadata: null,
    fits: [
      { platform: "instagram", post_format: "reel", label: "Instagram Reel", fits, messages: fits ? [] : [VERTICAL], blocker: null },
      { platform: "linkedin", post_format: "video", label: "LinkedIn Video", fits: true, messages: [], blocker: null },
    ],
    ...extra,
  };
}

let videos: VideoAsset[] = [];

function post(extra: Record<string, unknown> = {}): RoadmapCampaignSummary {
  return {
    id: "c1",
    campaign_type: "instagram",
    platform_hint: "instagram",
    x_post: null,
    linkedin_post: null,
    facebook_post: null,
    instagram_caption: "Caption",
    blog_title: null,
    image_url: "https://img/a.png",
    image_alt: "A generated chart",
    status: "pending_approval",
    scheduled_for: null,
    platform: "instagram",
    post_format: "feed",
    video: null,
    fit: null,
    video_formats: ["feed", "reel"],
    ...extra,
  } as RoadmapCampaignSummary;
}

function renderPanel(c: RoadmapCampaignSummary, props: { readOnly?: boolean; planStatus?: string } = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onUpdate = vi.fn();
  render(
    <QueryClientProvider client={queryClient}>
      <PostEditPanel
        campaign={c}
        charLimit={2200}
        postText="Caption"
        platformLabel="Instagram"
        onClose={vi.fn()}
        onUpdate={onUpdate}
        {...props}
      />
    </QueryClientProvider>,
  );
  return { onUpdate, queryClient };
}

beforeEach(() => {
  setPostFormat.mockReset();
  setSelection.mockReset();
  listVideos.mockReset();
  uploadImage.mockReset();
  trayUploads.addFiles.mockReset();
  trayUploads.options = null;
  videos = [];
  listVideos.mockImplementation(async () => ({
    items: videos,
    upload_limits: { max_bytes: 1e9, containers: ["mp4"], container_summary: "MP4 or MOV", mime_types: ["video/mp4"], extensions: [".mp4"], max_items: 5 },
    formats: [],
  }));
  setSelection.mockResolvedValue({ platform: "instagram", post_format: "reel", available_formats: [], locked: false, media_refs: [] } as never);
});

describe("PostEditPanel image alt", () => {
  it("gives the preview the stored alt text", () => {
    renderPanel(post());
    expect(screen.getByRole("img", { name: "A generated chart" })).toBeInTheDocument();
  });

  it("falls back to a plain description when no alt is stored", () => {
    renderPanel(post({ image_alt: null }));
    expect(screen.getByRole("img", { name: "Image for the Instagram post" })).toBeInTheDocument();
  });

  it("clears the stale alt when an image is uploaded", async () => {
    uploadImage.mockResolvedValue({ image_url: "https://img/b.png" });
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:preview"), revokeObjectURL: vi.fn() });
    const { onUpdate } = renderPanel(post());
    const input = document.querySelector('input[type="file"][accept^="image"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "b.png", { type: "image/png" })] } });
    await waitFor(() => expect(onUpdate).toHaveBeenCalledWith({ image_url: "https://img/b.png", image_alt: null }));
    expect(await screen.findByRole("img", { name: "Image for the Instagram post" })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "A generated chart" })).not.toBeInTheDocument();
  });
});

describe("PostEditPanel format", () => {
  it("offers the lane's formats as a Format choice", () => {
    renderPanel(post());
    const group = screen.getByRole("radiogroup", { name: /Format/ });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Post" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Reel" })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Video" })).not.toBeInTheDocument();
  });

  it("shows no Format choice for a lane with Post only", () => {
    renderPanel(post({ video_formats: ["feed"] }));
    expect(screen.queryByRole("radiogroup", { name: /Format/ })).not.toBeInTheDocument();
  });

  it("switches to Reel through the format PATCH and hides the image", async () => {
    setPostFormat.mockResolvedValue({ platform: "instagram", post_format: "reel", available_formats: [], locked: false, media_refs: [] } as never);
    const { onUpdate } = renderPanel(post());
    fireEvent.click(screen.getByRole("radio", { name: "Reel" }));
    await waitFor(() => expect(setPostFormat).toHaveBeenCalledWith("c1", "instagram", "reel"));
    await waitFor(() => expect(onUpdate).toHaveBeenCalledWith({ post_format: "reel", video: null, fit: null }));
    expect(await screen.findByRole("button", { name: "Add a video" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replace image" })).not.toBeInTheDocument();
    expect(screen.getByText("No video chosen for this Reel yet.")).toBeInTheDocument();
  });

  it("keeps the image when switching back to Post", async () => {
    setPostFormat.mockResolvedValue({ platform: "instagram", post_format: "feed", available_formats: [], locked: false, media_refs: [] } as never);
    const { onUpdate } = renderPanel(post({ post_format: "reel" }));
    fireEvent.click(screen.getByRole("radio", { name: "Post" }));
    await waitFor(() => expect(setPostFormat).toHaveBeenCalledWith("c1", "instagram", "feed"));
    expect(await screen.findByRole("img", { name: "A generated chart" })).toBeInTheDocument();
    for (const [updates] of onUpdate.mock.calls) expect(updates).not.toHaveProperty("image_url");
  });

  it("shows the API refusal of a format change", async () => {
    setPostFormat.mockRejectedValue(new APIError("This post is publishing.", "LEG_IN_FLIGHT", 409));
    renderPanel(post());
    fireEvent.click(screen.getByRole("radio", { name: "Reel" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This post is publishing.");
    expect(screen.getByRole("radio", { name: "Post" })).toHaveAttribute("aria-checked", "true");
  });

  it("locks format and video on a published post", () => {
    renderPanel(post({ status: "published", post_format: "reel" }), { readOnly: true });
    expect(screen.getByText("Published posts keep their format.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add a video" })).not.toBeInTheDocument();
  });

  it("locks format and video once the post is scheduled", () => {
    renderPanel(post({ status: "approved", scheduled_for: "2099-01-05T09:00:00" }), { planStatus: "approved" });
    expect(screen.getByText("This post is scheduled, so its format and video are fixed.")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Reel" })).toHaveAttribute("aria-disabled", "true");
  });

  it("lets every post change while the plan needs review, planned time or not", () => {
    renderPanel(post({ scheduled_for: "2099-01-05T09:00:00" }), { planStatus: "ready" });
    expect(screen.getByRole("radio", { name: "Reel" })).not.toHaveAttribute("aria-disabled", "true");
  });

  it("lets a post left unscheduled change after approve", () => {
    renderPanel(post({ status: "approved", scheduled_for: null }), { planStatus: "approved" });
    expect(screen.getByRole("radio", { name: "Reel" })).not.toHaveAttribute("aria-disabled", "true");
  });

  it("locks while the plan is still being written", () => {
    renderPanel(post(), { planStatus: "generating" });
    expect(screen.getByText("The format and video can change once the week plan is written.")).toBeInTheDocument();
  });

  it("says when the post uses a format outside the lane's choices, with nothing checked", () => {
    renderPanel(post({ post_format: "carousel" }));
    expect(screen.getByText("This post uses Carousel. Choose Post or Reel.")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Post" })).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("radio", { name: "Reel" })).toHaveAttribute("aria-checked", "false");
  });
});

describe("PostEditPanel video", () => {
  it("shows the chosen video with the backend fit line", async () => {
    videos = [video("v1", true)];
    renderPanel(
      post({
        post_format: "reel",
        video: { id: "v1", url: "https://v/v1.mp4", status: "ready", duration_seconds: 12 },
        fit: { fits: true, messages: [], blocker: null },
      }),
    );
    expect(await screen.findByText("Fits this Reel.")).toBeInTheDocument();
    expect(document.querySelector('[data-selected-video="v1"]')).not.toBeNull();
    expect(screen.getByRole("img", { name: "Video for this Instagram post" })).toBeInTheDocument();
  });

  it("refuses an unfit video in the list with the backend reason", async () => {
    videos = [video("v2", false)];
    renderPanel(post({ post_format: "reel" }));
    const use = await screen.findByRole("button", { name: /Use this video/ });
    expect(use).toHaveAttribute("aria-disabled", "true");
    expect(use).toHaveAccessibleDescription(VERTICAL);
    fireEvent.click(use);
    expect(setSelection).not.toHaveBeenCalled();
  });

  it("puts a fitting video from the list in the post", async () => {
    videos = [video("v3", true)];
    const { onUpdate } = renderPanel(post({ post_format: "reel" }));
    fireEvent.click(await screen.findByRole("button", { name: /Use this video/ }));
    await waitFor(() =>
      expect(setSelection).toHaveBeenCalledWith("c1", "instagram", { items: [{ media_item_id: "v3" }] }),
    );
    await waitFor(() =>
      expect(onUpdate).toHaveBeenCalledWith({
        video: expect.objectContaining({ id: "v3", status: "ready" }),
        fit: { fits: true, messages: [], blocker: null },
      }),
    );
  });

  it("uploads through the shipped tray hook and adds the video once ready", async () => {
    const { onUpdate, queryClient } = renderPanel(post({ post_format: "reel" }));
    const add = await screen.findByRole("button", { name: "Add a video" });
    fireEvent.click(add);
    const input = screen.getByTestId("post-video-input");
    const file = new File(["x"], "clip.mp4", { type: "video/mp4" });
    fireEvent.change(input, { target: { files: [file] } });
    expect(trayUploads.addFiles).toHaveBeenCalledWith([file]);

    // The upload confirmed: the hook names the new video, the list then shows it ready.
    act(() => trayUploads.options?.onUploaded?.("v9", "video"));
    videos = [video("v9", true)];
    await act(() => queryClient.invalidateQueries());
    await waitFor(() =>
      expect(setSelection).toHaveBeenCalledWith("c1", "instagram", { items: [{ media_item_id: "v9" }] }),
    );
    await waitFor(() => expect(onUpdate).toHaveBeenCalledWith(expect.objectContaining({ video: expect.objectContaining({ id: "v9" }) })));
  });

  it("refuses an unfit upload with the backend reason and does not select it", async () => {
    const { queryClient } = renderPanel(post({ post_format: "reel" }));
    await screen.findByRole("button", { name: "Add a video" });
    act(() => trayUploads.options?.onUploaded?.("v8", "video"));
    videos = [video("v8", false)];
    await act(() => queryClient.invalidateQueries());
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This video cannot go in the Instagram Reel.");
    expect(alert).toHaveTextContent(VERTICAL);
    expect(setSelection).not.toHaveBeenCalled();
  });

  it("refuses a file that is not a video", async () => {
    renderPanel(post({ post_format: "reel" }));
    await screen.findByRole("button", { name: "Add a video" });
    fireEvent.change(screen.getByTestId("post-video-input"), {
      target: { files: [new File(["x"], "a.png", { type: "image/png" })] },
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose a video file.");
    expect(trayUploads.addFiles).not.toHaveBeenCalled();
  });

  it("holds the panel while a new video processes: busy, Save and Cancel held with the reason", async () => {
    const { queryClient } = renderPanel(post({ post_format: "reel" }));
    await screen.findByRole("button", { name: "Add a video" });
    act(() => trayUploads.options?.onUploaded?.("v7", "video"));
    videos = [video("v7", true, { status: "pending", expires_at: "2099-01-01T00:00:00Z" })];
    await act(() => queryClient.invalidateQueries());
    const region = screen.getByRole("region", { name: "Edit Instagram post" });
    await waitFor(() => expect(region).toHaveAttribute("aria-busy", "true"));
    const cancel = screen.getByRole("button", { name: "Cancel" });
    expect(cancel).toHaveAttribute("aria-disabled", "true");
    expect(cancel).toHaveAccessibleDescription(KEEP_OPEN);
    expect(screen.getByRole("button", { name: "Save changes" })).toHaveAccessibleDescription(KEEP_OPEN);
  });

  it("ends the wait when the new video reports a failed status", async () => {
    const { queryClient } = renderPanel(post({ post_format: "reel" }));
    await screen.findByRole("button", { name: "Add a video" });
    act(() => trayUploads.options?.onUploaded?.("v6", "video"));
    videos = [video("v6", true, { status: "failed" as never })];
    await act(() => queryClient.invalidateQueries());
    expect(await screen.findByRole("alert")).toHaveTextContent(PROCESSING_FAILED);
    await waitFor(() => expect(screen.getByRole("button", { name: "Cancel" })).not.toHaveAttribute("aria-disabled", "true"));
    expect(setSelection).not.toHaveBeenCalled();
  });

  it("ends the wait when the new video disappears from the list", async () => {
    const { queryClient } = renderPanel(post({ post_format: "reel" }));
    await screen.findByRole("button", { name: "Add a video" });
    act(() => trayUploads.options?.onUploaded?.("v5", "video"));
    videos = [video("v5", true, { status: "pending", expires_at: "2099-01-01T00:00:00Z" })];
    await act(() => queryClient.invalidateQueries());
    await waitFor(() => expect(screen.getByRole("button", { name: "Cancel" })).toHaveAttribute("aria-disabled", "true"));
    videos = [];
    await act(() => queryClient.invalidateQueries());
    expect(await screen.findByRole("alert")).toHaveTextContent(PROCESSING_FAILED);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Cancel" })).not.toHaveAttribute("aria-disabled", "true"),
    );
  });

  it("gives up after ten minutes without a ready video", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const { queryClient } = renderPanel(post({ post_format: "reel" }));
      await screen.findByRole("button", { name: "Add a video" });
      act(() => trayUploads.options?.onUploaded?.("v4", "video"));
      videos = [video("v4", true, { status: "pending", expires_at: "2099-01-01T00:00:00Z" })];
      await act(() => queryClient.invalidateQueries());
      await act(async () => {
        vi.advanceTimersByTime(WAIT_LIMIT_MS);
      });
      expect(await screen.findByRole("alert")).toHaveTextContent(PROCESSING_FAILED);
      expect(setSelection).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});
