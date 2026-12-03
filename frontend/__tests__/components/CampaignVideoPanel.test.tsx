import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import {
  CampaignVideoPanel,
  formatBytes,
  formatLength,
  isExpired,
  lengthWarning,
  REPLACE_DONE_NOTICE,
  uploadProblem,
} from "@/components/campaigns/CampaignVideoPanel";
import { invalidateCampaignVideoState } from "@/hooks/useCampaignVideos";
import { VideoUploadError } from "@/lib/videoUpload";
import { campaignVideosApi } from "@/lib/api";
import { uploadVideoResumable } from "@/lib/videoUpload";
import type { VideoAsset, VideoAssetListResponse, VideoLimits } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignVideosApi: {
    list: vi.fn(),
    startUpload: vi.fn(),
    confirm: vi.fn(),
    remove: vi.fn(),
  },
  APIError: class APIError extends Error {
    status: number;
    constructor(message: string, _code = "", status = 0) {
      super(message);
      this.status = status;
    }
  },
}));

vi.mock("@/lib/videoUpload", async (orig) => {
  const actual = await orig<typeof import("@/lib/videoUpload")>();
  return {
    ...actual,
    uploadVideoResumable: vi.fn(),
    readVideoFacts: vi.fn(async () => ({ duration: 30, width: 1080, height: 1920 })),
  };
});

const reelLimits: VideoLimits = {
  label: "Instagram Reel",
  containers: ["mov", "mp4"],
  container_summary: "MP4 or MOV",
  video_codecs: ["h264", "hevc"],
  audio_codecs: ["aac"],
  min_duration_seconds: 3,
  max_duration_seconds: 900,
  min_bytes: null,
  max_bytes: 300_000_000,
  min_aspect_ratio: 0.01,
  max_aspect_ratio: 10,
  recommended_aspect_ratio: "9:16",
  min_width: null,
  max_width: 1920,
  min_height: null,
  max_height: null,
  min_frame_rate: 23,
  max_frame_rate: 60,
  complete: true,
  summary: ["MP4 or MOV file", "H.264 or HEVC (H.265) video with AAC sound", "Up to 300 MB", "3 seconds to 15 minutes long"],
};

const blocker = "Facebook Reel publishing is not available yet because its file size limit is not confirmed.";

function ready(overrides: Partial<VideoAsset> = {}): VideoAsset {
  return {
    id: "v1",
    status: "ready",
    url: "https://proj.supabase.co/storage/v1/object/public/campaign-videos/c/v1.mp4",
    filename: "launch.mp4",
    created_at: "2026-11-30T00:00:00",
    expires_at: null,
    metadata: {
      duration_seconds: 30, width: 1080, height: 1920, rotation: 0, container: "mp4",
      video_codec: "h264", audio_codec: "aac", frame_rate: 29.97, byte_size: 20_000_000, has_audio: true,
    },
    fits: [
      { platform: "instagram", post_format: "reel", label: "Instagram Reel", fits: true, messages: [], blocker: null },
      {
        platform: "instagram", post_format: "story", label: "Instagram video Story", fits: false,
        messages: ["This video is 3 minutes 20 seconds long. Instagram video Stories can be at most 1 minute long."],
        blocker: null,
      },
      { platform: "facebook_page", post_format: "reel", label: "Facebook Reel", fits: false, messages: [blocker], blocker },
    ],
    ...overrides,
  };
}

function listResponse(items: VideoAsset[] = []): VideoAssetListResponse {
  return {
    items,
    upload_limits: {
      max_bytes: 1_000_000_000,
      containers: ["mov", "mp4"],
      container_summary: "MP4 or MOV",
      mime_types: ["video/mp4", "video/quicktime"],
      extensions: [".mov", ".mp4"],
      max_items: 5,
    },
    formats: [
      { platform: "instagram", post_format: "reel", limits: reelLimits, blocker: null },
      { platform: "facebook_page", post_format: "reel", limits: { ...reelLimits, label: "Facebook Reel", complete: false }, blocker },
    ],
  };
}

function renderPanel(props: { readOnly?: boolean } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return render(<CampaignVideoPanel campaignId="camp-1" {...props} />, { wrapper });
}

beforeEach(() => {
  vi.mocked(campaignVideosApi.list).mockReset();
  vi.mocked(campaignVideosApi.startUpload).mockReset();
  vi.mocked(campaignVideosApi.confirm).mockReset();
  vi.mocked(campaignVideosApi.remove).mockReset();
  vi.mocked(uploadVideoResumable).mockReset();
});

describe("helpers", () => {
  it("formats bytes and length the way platforms state limits", () => {
    expect(formatBytes(1_000_000_000)).toBe("1 GB");
    expect(formatBytes(20_000_000)).toBe("20 MB");
    expect(formatLength(65)).toBe("1 minute 5 seconds");
    expect(formatLength(30)).toBe("30 seconds");
  });

  it("refuses other types and oversized files from the server rules", () => {
    const limits = listResponse().upload_limits;
    expect(uploadProblem(new File(["x"], "clip.webm", { type: "video/webm" }), limits)).toMatch(/MP4 or MOV/);
    const big = new File(["x"], "clip.mp4", { type: "video/mp4" });
    Object.defineProperty(big, "size", { value: 1_500_000_000 });
    expect(uploadProblem(big, limits)).toBe("This video is 1.5 GB. Videos can be at most 1 GB.");
    expect(uploadProblem(new File(["x"], "clip.mov", { type: "video/quicktime" }), limits)).toBeNull();
  });
});

describe("CampaignVideoPanel", () => {
  it("shows the rules up front from the API, the rights note, and no dashes", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse());
    const { container } = renderPanel();
    expect(await screen.findByTestId("video-upload-rules")).toHaveTextContent("MP4 or MOV file, up to 1 GB, at most 5 videos");
    expect(screen.getByText(/music and sound you have the rights to/)).toBeInTheDocument();
    expect(screen.getByTestId("video-format-rules-instagram-reel")).toHaveTextContent("3 seconds to 15 minutes long");
    expect(screen.getByTestId("video-format-rules-facebook_page-reel")).toHaveTextContent(blocker);
    const text = container.textContent ?? "";
    expect(text).not.toMatch(/—|--/);
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(screen.getByRole("button", { name: /Choose a video/ })).toBeEnabled();
  });

  it("lists each connected format with fit, reasons, and the Facebook blocker", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse([ready()]));
    renderPanel();
    expect(await screen.findByTestId("video-fit-instagram-reel")).toHaveTextContent("Instagram Reel: fits");
    expect(screen.getByTestId("video-fit-instagram-story")).toHaveTextContent("does not fit");
    expect(screen.getByTestId("video-fit-instagram-story")).toHaveTextContent("at most 1 minute long");
    expect(screen.getByTestId("video-fit-facebook_page-reel")).toHaveTextContent("not available yet");
    expect(screen.getByTestId("video-fit-facebook_page-reel")).toHaveTextContent(blocker);
    expect(screen.getByText(/30 seconds, 1080 by 1920 pixels/)).toBeInTheDocument();
  });

  it("is read-only in a locked gate", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse([ready()]));
    renderPanel({ readOnly: true });
    await screen.findByTestId("video-fit-instagram-reel");
    expect(screen.queryByRole("button", { name: /Choose a video/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
  });

  it("signs, uploads directly, confirms, and announces the result", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse());
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue({
      item: { ...ready(), status: "pending", metadata: null, fits: [] },
      upload: {
        endpoint: "https://proj.supabase.co/storage/v1/upload/resumable/sign", bucket: "campaign-videos",
        object_name: "camp-1/v1.mp4", token: "t", content_type: "video/mp4", chunk_size: 6291456,
        expires_at: "2026-12-01T00:00:00Z", api_key: null,
      },
    });
    vi.mocked(uploadVideoResumable).mockImplementation(async (_file, _ticket, opts) => {
      opts?.onProgress?.({ sent: 5, total: 10, retry: 0 });
    });
    vi.mocked(campaignVideosApi.confirm).mockResolvedValue(ready());
    const { container } = renderPanel();
    await screen.findByTestId("video-upload-rules");
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["0123456789"], "launch.mp4", { type: "video/mp4" })] } });
    await waitFor(() => expect(campaignVideosApi.confirm).toHaveBeenCalledWith("camp-1", "v1"));
    expect(campaignVideosApi.startUpload).toHaveBeenCalledWith("camp-1", {
      filename: "launch.mp4", content_type: "video/mp4", byte_size: 10,
    });
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("launch.mp4 is ready (30 seconds)."));
  });

  it("shows a refusal without uploading", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse());
    const { container } = renderPanel();
    await screen.findByTestId("video-upload-rules");
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "clip.avi", { type: "video/x-msvideo" })] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Upload an MP4 or MOV file.");
    expect(campaignVideosApi.startUpload).not.toHaveBeenCalled();
  });

  function ticketResponse(id = "v2") {
    return {
      item: { ...ready(), id, status: "pending" as const, metadata: null, fits: [] },
      upload: {
        endpoint: "https://proj.supabase.co/storage/v1/upload/resumable/sign", bucket: "campaign-videos",
        object_name: "camp-1/" + id + ".mp4", token: "t", content_type: "video/mp4", chunk_size: 6291456,
        expires_at: "2026-12-01T00:00:00Z", api_key: null,
      },
    };
  }

  function chooseVideo(container: HTMLElement) {
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["0123456789"], "new.mp4", { type: "video/mp4" })] } });
  }

  it("removes the pending upload when the user cancels", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse());
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue(ticketResponse());
    vi.mocked(campaignVideosApi.remove).mockResolvedValue(undefined);
    vi.mocked(uploadVideoResumable).mockRejectedValue(new VideoUploadError("Upload cancelled.", true));
    const { container } = renderPanel();
    await screen.findByTestId("video-upload-rules");
    chooseVideo(container);
    await waitFor(() => expect(campaignVideosApi.remove).toHaveBeenCalledWith("camp-1", "v2"));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Upload cancelled."));
    expect(campaignVideosApi.confirm).not.toHaveBeenCalled();
  });

  it("keeps the upload for a retry when the check hits a storage hiccup", async () => {
    const { APIError } = await import("@/lib/api");
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse());
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue(ticketResponse());
    vi.mocked(uploadVideoResumable).mockResolvedValue(undefined);
    vi.mocked(campaignVideosApi.confirm).mockRejectedValue(
      new APIError("We could not check the uploaded video. Try again in a moment.", "STORAGE_UNAVAILABLE", 503),
    );
    const { container } = renderPanel();
    await screen.findByTestId("video-upload-rules");
    chooseVideo(container);
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not check the uploaded video.");
    expect(campaignVideosApi.remove).not.toHaveBeenCalled();
  });

  it("offers Check again on an unconfirmed upload", async () => {
    const pending = {
      ...ready(), id: "p1", status: "pending" as const, metadata: null, fits: [],
      expires_at: new Date(Date.now() + 3_600_000).toISOString(),
    };
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse([pending]));
    vi.mocked(campaignVideosApi.confirm).mockResolvedValue(ready({ id: "p1" }));
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: /Check again/ }));
    await waitFor(() => expect(campaignVideosApi.confirm).toHaveBeenCalledWith("camp-1", "p1"));
  });

  it("replaces a video: the server swaps the posts on confirm and the notice says so (Epic 29 retro FN-8)", async () => {
    vi.mocked(campaignVideosApi.list)
      .mockResolvedValueOnce(listResponse([ready()]))
      .mockResolvedValue(listResponse([ready({ id: "v2" })]));
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue(ticketResponse());
    vi.mocked(uploadVideoResumable).mockResolvedValue(undefined);
    vi.mocked(campaignVideosApi.confirm).mockResolvedValue(ready({ id: "v2" }));
    const { container } = renderPanel();
    await screen.findByTestId("video-asset-v1");
    fireEvent.click(screen.getByText("Replace"));
    chooseVideo(container);
    expect(await screen.findByText(new RegExp(REPLACE_DONE_NOTICE))).toBeInTheDocument();
    expect(campaignVideosApi.startUpload).toHaveBeenCalledWith("camp-1", expect.objectContaining({ replaces_id: "v1" }));
    // The server removed the earlier video; the client never deletes it.
    expect(campaignVideosApi.remove).not.toHaveBeenCalled();
  });

  it("says when Replace kept the earlier video for a published post (Epic 29 retro FN-8)", async () => {
    vi.mocked(campaignVideosApi.list)
      .mockResolvedValueOnce(listResponse([ready()]))
      .mockResolvedValue(listResponse([ready(), ready({ id: "v2" })]));
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue(ticketResponse());
    vi.mocked(uploadVideoResumable).mockResolvedValue(undefined);
    vi.mocked(campaignVideosApi.confirm).mockResolvedValue(ready({ id: "v2" }));
    const { container } = renderPanel();
    await screen.findByTestId("video-asset-v1");
    fireEvent.click(screen.getByText("Replace"));
    chooseVideo(container);
    expect(await screen.findByText(/so it was kept/)).toBeInTheDocument();
  });

  it("returns focus to Remove when the remove dialog is closed with Esc (Kit 4.4)", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse([ready()]));
    renderPanel();
    await screen.findByTestId("video-asset-v1");
    const remove = screen.getByRole("button", { name: /^Remove/ });
    remove.focus();
    fireEvent.click(remove);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(remove).toHaveFocus();
  });

  it("refreshes the post formats when a video is removed (Epic 29 retro FN-7)", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const spy = vi.spyOn(client, "invalidateQueries");
    invalidateCampaignVideoState(client, "camp-1");
    const keys = spy.mock.calls.map((call) => JSON.stringify(call[0]?.queryKey));
    expect(keys).toContain(JSON.stringify(["campaign-videos", "camp-1"]));
    expect(keys).toContain(JSON.stringify(["campaign-post-formats", "camp-1"]));
  });

  it("no longer says video posts cannot be chosen (Epic 29 retro FN-9)", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse());
    renderPanel();
    expect(await screen.findByText(/Choose this video in a Reel, Story or video post/)).toBeInTheDocument();
    expect(screen.queryByText(/cannot be chosen yet/)).toBeNull();
  });

  it("counts only live videos toward the maximum", async () => {
    const expired = {
      ...ready(), status: "pending" as const, metadata: null, fits: [], expires_at: "2020-01-01T00:00:00Z",
    };
    const items = [1, 2, 3, 4, 5].map((n) => ({ ...expired, id: "e" + n }));
    vi.mocked(campaignVideosApi.list).mockResolvedValue(listResponse(items));
    renderPanel();
    expect(await screen.findByRole("button", { name: /Choose a video/ })).toBeEnabled();
    expect(isExpired(items[0])).toBe(true);
  });

  it("warns early when no connected format accepts the length", () => {
    const formats = listResponse().formats;
    expect(lengthWarning(30, formats)).toBeNull();
    expect(lengthWarning(1200, formats)).toMatch(/20 minutes long, which none of your connected video formats accepts/);
  });
});

