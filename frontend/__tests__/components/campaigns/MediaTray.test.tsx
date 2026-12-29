import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within, fireEvent, act, createEvent } from "@testing-library/react";
import { MediaTray, type MediaTrayProps } from "@/components/campaigns/MediaTray";
import { campaignMediaApi, campaignsApi, campaignVideosApi, subscriptionsApi } from "@/lib/api";
import { COVER_REMOVED, COVER_UNREADABLE, CoverError, imageToCover } from "@/lib/videoCover";
import { uploadVideoResumable } from "@/lib/videoUpload";
import type { CampaignPostFormatState, MediaItem, VideoAsset, VideoAssetListResponse } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignsApi: { getPostFormats: vi.fn(), regenerateImage: vi.fn(), patchImage: vi.fn() },
  campaignMediaApi: { list: vi.fn(), upload: vi.fn(), remove: vi.fn(), setSelection: vi.fn(), patchAlt: vi.fn() },
  campaignVideosApi: { list: vi.fn(), startUpload: vi.fn(), confirm: vi.fn(), remove: vi.fn() },
  subscriptionsApi: { getMe: vi.fn() },
  APIError: class APIError extends Error {
    status: number;
    constructor(message: string, _code = "", status = 0) {
      super(message);
      this.status = status;
    }
  },
}));

// The canvas work has its own tests (videoCover.test.ts).
vi.mock("@/lib/videoCover", async (orig) => ({
  ...(await orig<typeof import("@/lib/videoCover")>()),
  imageToCover: vi.fn(),
}));

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, push: vi.fn(), replace: vi.fn() }) }));

vi.mock("@/lib/videoUpload", async (orig) => {
  const actual = await orig<typeof import("@/lib/videoUpload")>();
  return { ...actual, uploadVideoResumable: vi.fn(), readVideoFacts: vi.fn(async () => null) };
});

function image(id: string, alt: string | null = null): MediaItem {
  return { id, url: `https://cdn/${id}.png`, alt, media_type: "image", position: 0, created_at: "2026-12-01T00:00:00" };
}

function video(id: string, overrides: Partial<VideoAsset> = {}): VideoAsset {
  return {
    id, status: "ready", url: `https://cdn/${id}.mp4`, filename: `${id}.mp4`, created_at: "2026-12-01T00:00:00",
    expires_at: null,
    metadata: {
      duration_seconds: 24, width: 1080, height: 1920, rotation: 0, container: "mp4",
      video_codec: "h264", audio_codec: "aac", frame_rate: 30, byte_size: 1, has_audio: true,
    },
    fits: [],
    ...overrides,
  };
}

function videoList(items: VideoAsset[] = []): VideoAssetListResponse {
  return {
    items,
    upload_limits: {
      max_bytes: 1_000_000_000, containers: ["mov", "mp4"], container_summary: "MP4 or MOV",
      mime_types: ["video/mp4", "video/quicktime"], extensions: [".mov", ".mp4"], max_items: 5,
    },
    formats: [],
  };
}

function leg(platform: string, post_format: CampaignPostFormatState["post_format"], refs: string[] = [], status = "pending", content?: CampaignPostFormatState["content"]): CampaignPostFormatState {
  return { platform, post_format, available_formats: [post_format], locked: false, media_refs: refs, status, content };
}

function subscription(limit: number, used: number) {
  return { plan_limits: { image_gens: limit }, image_gen_used: used } as never;
}

const onFeaturedChange = vi.fn();

function renderTray(props: Partial<MediaTrayProps> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return render(
    <MediaTray
      campaignId="camp-1"
      hasArticle
      featuredUrl={null}
      featuredAlt={null}
      onFeaturedChange={onFeaturedChange}
      imageRegenCount={0}
      readOnly={false}
      {...props}
    />,
    { wrapper },
  );
}

const status = () => screen.getByTestId("media-tray-status");
const EMPTY = "No media yet. Add images or a video, or generate an image.";
const MAX_VIDEOS = "This Campaign holds the most videos it can. Replace one, or remove one to add another.";

/** Waits until the pool or video list has loaded an item into the tray. */
const trayItem = (key: string) =>
  waitFor(() => {
    const el = document.querySelector(`[data-tray-item="${key}"]`);
    expect(el).not.toBeNull();
    return el as HTMLElement;
  });

async function openMenu(name: string | RegExp) {
  fireEvent.click(await screen.findByRole("button", { name }));
  return screen.getByRole("menu");
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [] });
  vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList());
  vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [] });
  vi.mocked(subscriptionsApi.getMe).mockResolvedValue(subscription(10, 3));
});

describe("MediaTray (kit 6.2, Story 34-18)", () => {
  it("shows a deleted video as Deleted, with its day and its posts and nothing to do (Story 36-9)", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(
      videoList([video("gone", { status: "removed", url: null, removed_at: "2027-01-09T17:00:00Z" })]),
    );
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [leg("instagram", "reel", ["gone"], "published")] });
    renderTray();
    const item = await trayItem("video-gone");
    expect(item.querySelector('[data-media-thumb="removed"]')).not.toBeNull();
    expect(within(item).getByText("Deleted")).toBeInTheDocument();
    expect(within(item).getByText("Deleted on 9 Jan 2027.")).toBeInTheDocument();
    expect(await within(item).findByText("Used in: Instagram Reel")).toBeInTheDocument();
    expect(within(item).queryByText("0:24")).toBeNull();
    // Only a published post holds it, so there is nothing to do.
    expect(within(item).queryByRole("button")).toBeNull();
    // Its name leads, once: the tile itself only says what it is.
    expect(within(item).getAllByText("gone.mp4")).toHaveLength(1);
    expect(item.innerHTML.match(/gone\.mp4/g)).toHaveLength(1);
  });

  it("offers Replace on a deleted video while a post that is not out still holds it (Story 36-9)", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(
      videoList([video("gone", { status: "removed", url: null, removed_at: "2027-01-09T17:00:00Z" })]),
    );
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [leg("instagram", "reel", ["gone"], "published"), leg("linkedin", "video", ["gone"])],
    });
    vi.mocked(campaignVideosApi.startUpload).mockReturnValue(new Promise(() => undefined));
    const { unmount } = renderTray();
    const menu = await openMenu("Options for deleted video 1");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Replace"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
    fireEvent.change(screen.getByTestId("media-tray-replace-video"), {
      target: { files: [new File(["x"], "new.mp4", { type: "video/mp4" })] },
    });
    await waitFor(() =>
      expect(campaignVideosApi.startUpload).toHaveBeenCalledWith(
        "camp-1",
        expect.objectContaining({ filename: "new.mp4", replaces_id: "gone" }),
      ),
    );
    unmount();
    renderTray({ readOnly: true });
    await trayItem("video-gone");
    expect(screen.queryByRole("button", { name: /Options for deleted/ })).toBeNull();
  });

  it.each([false, true])("says when a posted video will be deleted and offers Download, read-only %s (Story 36-9)", async (readOnly) => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1", { deletes_at: "2027-01-04T17:00:00Z" })]));
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    renderTray({ readOnly });
    const item = await trayItem("video-v1");
    expect(within(item).getByText("Will be deleted on 4 Jan 2027.")).toBeInTheDocument();
    const menu = await openMenu(/Options for video 1/);
    if (readOnly) expect(within(menu).getAllByRole("menuitem")).toHaveLength(1);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Download" }));
    expect(open).toHaveBeenCalledWith("https://cdn/v1.mp4?download=v1.mp4", "_blank", "noopener,noreferrer");
    open.mockRestore();
  });

  it("has room for a new video next to five deleted ones (Story 36-9)", async () => {
    const gone = ["a", "b", "c", "d", "e"].map((id) => video(id, { status: "removed", url: null }));
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList(gone));
    vi.mocked(campaignVideosApi.startUpload).mockReturnValue(new Promise(() => undefined));
    renderTray();
    await trayItem("video-e");
    fireEvent.change(screen.getByTestId("media-tray-add-input"), {
      target: { files: [new File(["x"], "new.mp4", { type: "video/mp4" })] },
    });
    await waitFor(() => expect(campaignVideosApi.startUpload).toHaveBeenCalled());
    expect(screen.queryByText(new RegExp(MAX_VIDEOS))).toBeNull();
  });

  it("shows the featured image first with its tab and the video with its duration, in one tray", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("other", "Desk"), image("feat", "Spring banner")] });
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1")]));
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [leg("linkedin", "feed"), leg("instagram", "reel", ["v1"]), leg("linkedin", "video", ["v1"])],
    });
    renderTray({ featuredUrl: "https://cdn/feat.png", featuredAlt: "Spring banner" });

    const tray = screen.getByRole("region", { name: "Media" });
    expect(screen.getByRole("heading", { level: 2, name: "Media" })).toHaveClass("font-body", "text-base", "font-semibold");
    expect(tray).toHaveClass("bg-paper-deep");
    const list = await screen.findByRole("list", { name: "Campaign media" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(3));
    const [first, second, third] = within(list).getAllByRole("listitem");
    expect(within(first).getByRole("img", { name: "Spring banner" })).toBeInTheDocument();
    expect(within(first).getByText("Featured")).toBeInTheDocument();
    expect(within(second).queryByText("Featured")).toBeNull();
    expect(within(third).getByText("0:24")).toBeInTheDocument();
    expect(within(tray).getByText("3 items")).toBeInTheDocument();
    await waitFor(() => expect(within(first).getByText("Used in: LinkedIn")).toBeInTheDocument());
    expect(within(second).getByText("Not used yet")).toBeInTheDocument();
    expect(within(third).getByText("Used in: Instagram Reel, LinkedIn Video")).toBeInTheDocument();
  });

  it("names items without alt text by their place, and menus by alt text, file name or untitled", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Spring banner"), image("b")] });
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1", { filename: null })]));
    renderTray();
    expect(await screen.findByRole("img", { name: "Image 2 of 3, no alt text" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Options for image 1, Spring banner" })).toHaveClass("size-11");
    expect(screen.getByRole("button", { name: "Options for image 2, untitled" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Options for video 1, untitled" })).toBeInTheDocument();
    expect(screen.getByText("1 item".replace("1 item", "3 items"))).toBeInTheDocument();
  });

  it("says 1 item for one item", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "A")] });
    renderTray();
    expect(await screen.findByText("1 item")).toBeInTheDocument();
  });

  it("keeps the band with the empty line and both buttons when there is no media", async () => {
    renderTray();
    expect(await screen.findByText("No media yet. Add images or a video, or generate an image.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add media" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Generate image" })).toBeEnabled();
    expect(screen.getByText("0 items")).toBeInTheDocument();
  });

  it("collapses to two rows with Show all", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({
      items: Array.from({ length: 10 }, (_, i) => image(`i${i}`, `Photo ${i}`)),
    });
    renderTray();
    const list = await screen.findByRole("list", { name: "Campaign media" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(8));
    fireEvent.click(screen.getByRole("button", { name: "Show all 10" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(10);
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  it("generates an image, labelled Generate image, with the monthly allowance left", async () => {
    vi.mocked(campaignsApi.regenerateImage).mockResolvedValue({ image_url: "https://cdn/gen.png", image_alt: "Gen", image_regen_count: 1 });
    renderTray();
    expect(await screen.findByText("7 of 10 left")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate image" }));
    await waitFor(() => expect(campaignsApi.regenerateImage).toHaveBeenCalledWith("camp-1"));
    await waitFor(() => expect(onFeaturedChange).toHaveBeenCalledWith("https://cdn/gen.png", "Gen"));
    expect(status()).toHaveTextContent("Image generated. It is the featured image.");
  });

  it("disables Generate image when the monthly allowance is used, and keeps Add media enabled", async () => {
    vi.mocked(subscriptionsApi.getMe).mockResolvedValue(subscription(10, 10));
    renderTray();
    // The reason wrapper remounts the button, so look it up again.
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Generate image" })).toHaveAttribute("aria-disabled", "true"),
    );
    const generate = screen.getByRole("button", { name: "Generate image" });
    expect(generate).toHaveAccessibleDescription("No image generations left this month.");
    expect(screen.getByText("0 of 10 left")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add media" })).toBeEnabled();
    fireEvent.click(generate);
    expect(campaignsApi.regenerateImage).not.toHaveBeenCalled();
  });

  it.each([
    ["past_due", "Payment due."],
    ["canceled", "Your plan is canceled."],
    ["trial_expired", "Your trial has ended."],
  ])("disables Generate image with the reason when the plan is %s, keeping the usage line", async (planStatus, reason) => {
    vi.mocked(subscriptionsApi.getMe).mockResolvedValue({
      status: planStatus,
      plan_limits: { image_gens: 10 },
      image_gen_used: 3,
    } as never);
    renderTray();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Generate image" })).toHaveAccessibleDescription(reason),
    );
    const generate = screen.getByRole("button", { name: "Generate image" });
    expect(generate).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("7 of 10 left")).toBeInTheDocument();
    fireEvent.click(generate);
    expect(campaignsApi.regenerateImage).not.toHaveBeenCalled();
  });

  it("disables Generate image when the Campaign used its 3 generations", async () => {
    renderTray({ imageRegenCount: 3 });
    await screen.findByText("7 of 10 left this month, 0 of 3 for this Campaign");
    const generate = screen.getByRole("button", { name: "Generate image" });
    expect(generate).toHaveAttribute("aria-disabled", "true");
    expect(generate).toHaveAccessibleDescription("This Campaign has used its 3 image generations.");
    expect(screen.getByRole("button", { name: "Add media" })).toBeEnabled();
  });

  it("hides add, generate, replace and remove on a published Campaign and keeps alt text for unpublished images and Download", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Free"), image("b", "Used")] });
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1")]));
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [leg("instagram", "carousel", ["b"], "published")] });
    renderTray({ readOnly: true });
    const menu = await openMenu("Options for image 1, Free");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Edit alt text"]);
    expect(screen.queryByRole("button", { name: "Add media" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Generate image" })).toBeNull();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Options for image 2, Used" })).toBeNull());
    // A video can still be saved (Story 36-9), and nothing else.
    fireEvent.keyDown(menu, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
    const videoMenu = await openMenu(/Options for video/);
    expect(within(videoMenu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Download"]);
    expect(screen.queryByTestId("media-tray-add-input")).toBeNull();
  });

  it("uploads an image, announces start and completion, and makes it featured on an article Campaign with none", async () => {
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new", null));
    vi.mocked(campaignsApi.patchImage).mockResolvedValue({ image_url: "https://cdn/new.png", image_alt: "" });
    renderTray();
    const file = new File(["png"], "new.png", { type: "image/png" });
    fireEvent.change(screen.getByTestId("media-tray-add-input"), { target: { files: [file] } });
    expect(status()).toHaveTextContent("Uploading new.png.");
    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledWith("camp-1", file));
    await waitFor(() => expect(campaignsApi.patchImage).toHaveBeenCalledWith("camp-1", { image_url: "https://cdn/new.png", image_alt: "" }));
    expect(onFeaturedChange).toHaveBeenCalledWith("https://cdn/new.png", null);
    await waitFor(() => expect(status()).toHaveTextContent("new.png uploaded. It is the featured image."));
  });

  it("does not make an added image featured without an article", async () => {
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new", null));
    renderTray({ hasArticle: false });
    fireEvent.change(screen.getByTestId("media-tray-add-input"), {
      target: { files: [new File(["png"], "new.png", { type: "image/png" })] },
    });
    await waitFor(() => expect(status()).toHaveTextContent("new.png uploaded."));
    expect(campaignsApi.patchImage).not.toHaveBeenCalled();
  });

  it("shows a failed upload with Upload failed. and Retry on the thumb and in the menu, announced once", async () => {
    renderTray();
    const big = new File(["x"], "big.png", { type: "image/png" });
    Object.defineProperty(big, "size", { value: 6 * 1024 * 1024 });
    fireEvent.change(screen.getByTestId("media-tray-add-input"), { target: { files: [big] } });
    expect(await screen.findByText("Upload failed.")).toBeInTheDocument();
    expect(screen.getByText("Image must be under 5 MB.")).toBeInTheDocument();
    expect(status()).toHaveTextContent("big.png did not upload. Image must be under 5 MB.");
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Retry big.png" })).toBeInTheDocument();
    const menu = await openMenu(/Options for image 1, big\.png/);
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Retry", "Remove"]);
  });

  it("retries a failed network upload", async () => {
    const { APIError } = await import("@/lib/api");
    vi.mocked(campaignMediaApi.upload)
      .mockRejectedValueOnce(new APIError("Image upload failed. Check your connection and try again.", "NETWORK_ERROR", 0))
      .mockResolvedValueOnce(image("ok", null));
    renderTray({ hasArticle: false });
    fireEvent.change(screen.getByTestId("media-tray-add-input"), {
      target: { files: [new File(["png"], "a.png", { type: "image/png" })] },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Retry a.png" }));
    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(status()).toHaveTextContent("a.png uploaded."));
    expect(screen.queryByText("Upload failed.")).toBeNull();
  });

  it("uploads a dropped video with its percent and checks it", async () => {
    let finish: () => void = () => {};
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue({ item: video("nv", { status: "pending" }), upload: {} as never });
    vi.mocked(uploadVideoResumable).mockImplementation(async (_file, _ticket, opts) => {
      opts?.onProgress?.({ sent: 50, total: 100, retry: 0 });
      await new Promise<void>((resolve) => (finish = resolve));
    });
    vi.mocked(campaignVideosApi.confirm).mockResolvedValue(video("nv"));
    renderTray();
    await screen.findByText("No media yet. Add images or a video, or generate an image.");
    const file = new File(["mp4"], "clip.mp4", { type: "video/mp4" });
    fireEvent.drop(screen.getByRole("region", { name: "Media" }), { dataTransfer: { files: [file] } });
    expect(await screen.findByText("50%")).toBeInTheDocument();
    expect(status()).toHaveTextContent("Uploading clip.mp4.");
    await act(async () => finish());
    await waitFor(() => expect(campaignVideosApi.confirm).toHaveBeenCalledWith("camp-1", "nv"));
    await waitFor(() => expect(status()).toHaveTextContent("clip.mp4 uploaded."));
  });

  it("states when a pending video upload expires, and when it has expired", async () => {
    const soon = new Date(Date.now() + 2 * 24 * 60 * 60 * 1000 + 60_000).toISOString();
    vi.mocked(campaignVideosApi.list).mockResolvedValue(
      videoList([
        video("p", { status: "pending", expires_at: soon, metadata: null }),
        video("x", { status: "pending", expires_at: "2020-01-01T00:00:00Z", metadata: null }),
      ]),
    );
    renderTray();
    expect(await screen.findByText("Expires in 2 days")).toBeInTheDocument();
    expect(screen.getByText("Expired. Upload again.")).toBeInTheDocument();
  });
});

describe("MediaTray item menu (Story 34-19)", () => {
  it("removes a used video after naming the posts it leaves without media", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1")]));
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [leg("instagram", "reel", ["v1"]), leg("linkedin", "video", ["v1"])],
    });
    vi.mocked(campaignVideosApi.remove).mockResolvedValue(undefined);
    renderTray();
    await screen.findByText("Used in: Instagram Reel, LinkedIn Video");
    const menu = await openMenu("Options for video 1, v1.mp4");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this video?" });
    expect(
      within(dialog).getByText("It is used by Instagram Reel and LinkedIn Video. Those posts will need new media."),
    ).toBeInTheDocument();
    const confirm = within(dialog).getByRole("button", { name: "Remove video" });
    // Danger tone: Cancel takes focus first.
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    fireEvent.click(confirm);
    await waitFor(() => expect(campaignVideosApi.remove).toHaveBeenCalledWith("camp-1", "v1"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(status()).toHaveTextContent("Video removed.");
  });

  it("says a cover's post goes back to the platform's own cover when its image is removed (Story 36-8b)", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", "Frame at 0:04.2 of v1.mp4")] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [{ ...leg("instagram", "reel", ["v1"]), cover_media_id: "c", takes_cover: true }],
    });
    renderTray();
    await screen.findByText("Used in: Instagram Reel cover");
    const menu = await openMenu("Options for image 1, Frame at 0:04.2 of v1.mp4");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this image?" });
    expect(
      within(dialog).getByText("It is the cover of your Instagram Reel. Instagram will pick the cover instead."),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/will need new media/)).toBeNull();
  });

  it("replaces a cover with a JPEG and keeps it the cover (Story 36-8b)", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", "Frame at 0:04.2 of v1.mp4")] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [{ ...leg("instagram", "reel", ["v1"]), cover_media_id: "c", cover_offset_ms: 4200, takes_cover: true }],
    });
    vi.mocked(imageToCover).mockResolvedValue(new Blob(["jpeg"], { type: "image/jpeg" }));
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new"));
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(leg("instagram", "reel", ["v1"]));
    vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    renderTray();
    await screen.findByText("Used in: Instagram Reel cover");
    const menu = await openMenu("Options for image 1, Frame at 0:04.2 of v1.mp4");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
    const file = new File(["png"], "new.png", { type: "image/png" });
    fireEvent.change(screen.getByTestId("media-tray-replace-image"), { target: { files: [file] } });
    await waitFor(() => expect(campaignMediaApi.remove).toHaveBeenCalledWith("camp-1", "c"));
    expect(imageToCover).toHaveBeenCalledWith(file);
    expect(vi.mocked(campaignMediaApi.upload).mock.calls[0][1].type).toBe("image/jpeg");
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [{ media_item_id: "v1", caption: null }],
      cover_media_id: "new",
    });
    // The old name says which frame it was, which the new image is not.
    expect(campaignMediaApi.patchAlt).toHaveBeenCalledWith("camp-1", "new", "Cover for v1.mp4");
  });

  describe("covers in Media (Story 36-8b)", () => {
    const FRAME = "Frame at 0:04.2 of v1.mp4";
    const reel = (extra: Partial<CampaignPostFormatState> = {}) => ({
      ...leg("instagram", "reel", ["v1"]),
      cover_media_id: "c",
      takes_cover: true,
      ...extra,
    });
    const png = (size?: number) => {
      const file = new File(["png"], "new.png", { type: "image/png" });
      if (size) Object.defineProperty(file, "size", { value: size });
      return file;
    };

    beforeEach(() => {
      vi.mocked(imageToCover).mockReset().mockResolvedValue(new Blob(["jpeg"], { type: "image/jpeg" }));
      vi.mocked(campaignMediaApi.upload).mockReset().mockResolvedValue(image("new"));
      vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(leg("instagram", "reel", ["v1"]));
      vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("new"));
      vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    });

    async function replace(alt: string, file: File) {
      const menu = await openMenu(`Options for image 1, ${alt}`);
      fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
      fireEvent.change(screen.getByTestId("media-tray-replace-image"), { target: { files: [file] } });
    }

    it("names both uses of an image that is in a post and a cover", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", "Desk")] });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
        posts: [reel(), { ...leg("x", "video", ["v1"]), cover_media_id: "c", takes_cover: true }, leg("linkedin", "multi_image", ["c"])],
      });
      renderTray();
      await screen.findByText(/^Used in: .*Instagram Reel cover/);
      const menu = await openMenu("Options for image 1, Desk");
      fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
      const dialog = await screen.findByRole("dialog", { name: "Remove this image?" });
      expect(within(dialog).getByText(/^It is used by LinkedIn .*Those posts will need new media\.$/)).toBeInTheDocument();
      expect(
        within(dialog).getByText("It is the cover of your Instagram Reel and X Video. Each platform will pick its own cover instead."),
      ).toBeInTheDocument();
    });

    it("does not offer Remove for the cover of a published post, and says why", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", "Desk")] });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel({ status: "published" })] });
      renderTray();
      await screen.findByText("Used in: Instagram Reel cover");
      const menu = await openMenu("Options for image 1, Desk");
      const remove = within(menu).getByRole("menuitem", { name: /Remove/ });
      expect(remove).toHaveAttribute("aria-disabled", "true");
      expect(remove).toHaveAccessibleDescription("It is part of a published post.");
      fireEvent.click(remove);
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("uploads nothing and says why when the new cover cannot be read", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", FRAME)] });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel()] });
      vi.mocked(imageToCover).mockRejectedValue(new CoverError(COVER_UNREADABLE));
      renderTray();
      await screen.findByText("Used in: Instagram Reel cover");
      await replace(FRAME, png());
      expect((await screen.findAllByText(new RegExp(COVER_UNREADABLE))).length).toBeGreaterThan(0);
      expect(campaignMediaApi.upload).not.toHaveBeenCalled();
    });

    it("checks the 5 MB limit on the JPEG a cover becomes, not on the file", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", FRAME)] });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel()] });
      renderTray();
      await screen.findByText("Used in: Instagram Reel cover");
      await replace(FRAME, png(9 * 1024 * 1024));
      await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1));
      expect(vi.mocked(campaignMediaApi.upload).mock.calls[0][1].type).toBe("image/jpeg");
    });

    it("keeps the original for a post image and makes a JPEG only for the cover", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", "Desk")] });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel(), leg("linkedin", "multi_image", ["c", "b"])] });
      vi.mocked(campaignMediaApi.upload).mockResolvedValueOnce(image("new")).mockResolvedValueOnce(image("jpeg"));
      renderTray();
      await screen.findByText(/^Used in: .*Instagram Reel cover/);
      const file = png();
      await replace("Desk", file);
      await waitFor(() => expect(campaignMediaApi.remove).toHaveBeenCalledWith("camp-1", "c"));
      expect(vi.mocked(campaignMediaApi.upload).mock.calls[0][1]).toBe(file);
      expect(vi.mocked(campaignMediaApi.upload).mock.calls[1][1].type).toBe("image/jpeg");
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
        items: [{ media_item_id: "v1", caption: null }],
        cover_media_id: "jpeg",
      });
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "linkedin", {
        items: [{ media_item_id: "new", caption: null }, { media_item_id: "b", caption: null }],
      });
    });

    it("makes no JPEG when only a published post or one that takes no cover has it", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", "Desk")] });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
        posts: [reel({ status: "published" }), { ...leg("facebook_page", "reel", ["v1"]), cover_media_id: "c", takes_cover: false }],
      });
      renderTray();
      await screen.findByText("Used in: Instagram Reel cover");
      const file = png();
      await replace("Desk", file);
      await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledWith("camp-1", file));
      expect(imageToCover).not.toHaveBeenCalled();
      expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
    });

    it("reads the posts before it decides: a cover chosen in another tab becomes a JPEG too", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", "Desk")] });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel({ cover_media_id: null })] });
      renderTray();
      await screen.findByText("Not used yet");
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel()] });
      await replace("Desk", png());
      await waitFor(() => expect(imageToCover).toHaveBeenCalled());
      await waitFor(() =>
        expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", expect.objectContaining({ cover_media_id: "new" })),
      );
    });

    it("says that the cover went when its video is replaced", async () => {
      vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1")]));
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel()] });
      vi.mocked(campaignVideosApi.startUpload).mockResolvedValue({ item: video("v2", { status: "pending" }), upload: {} as never });
      vi.mocked(uploadVideoResumable).mockResolvedValue(undefined);
      vi.mocked(campaignVideosApi.confirm).mockImplementation(async () => {
        vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v2")]));
        vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel({ media_refs: ["v2"], cover_media_id: null })] });
        return video("v2");
      });
      renderTray();
      await screen.findByText("Used in: Instagram Reel");
      const menu = await openMenu("Options for video 1, v1.mp4");
      fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
      fireEvent.change(screen.getByTestId("media-tray-replace-video"), {
        target: { files: [new File(["mp4"], "v2.mp4", { type: "video/mp4" })] },
      });
      expect((await screen.findAllByText(new RegExp(COVER_REMOVED.replace(/\./g, "\\.")))).length).toBeGreaterThan(0);
    });

    it("never makes a cover's working name or a file name the public alt text", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("c", FRAME)] });
      vi.mocked(campaignsApi.patchImage).mockResolvedValue({ image_url: "https://cdn/c.png", image_alt: "" });
      renderTray();
      const menu = await openMenu(`Options for image 1, ${FRAME}`);
      fireEvent.click(within(menu).getByRole("menuitem", { name: "Make featured image" }));
      await waitFor(() =>
        expect(campaignsApi.patchImage).toHaveBeenCalledWith("camp-1", { image_url: "https://cdn/c.png", image_alt: "" }),
      );
      await waitFor(() => expect(status()).toHaveTextContent("Featured image changed. Add alt text for it."));
      const again = await openMenu(`Options for image 1, ${FRAME}`);
      fireEvent.click(within(again).getByRole("menuitem", { name: "Edit alt text" }));
      const dialog = await screen.findByRole("dialog", { name: "Edit alt text" });
      expect(within(dialog).getByLabelText("Alt text")).toHaveValue("");
    });
  });

  it("shows the API message in the dialog when removing fails", async () => {
    const { APIError } = await import("@/lib/api");
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Desk")] });
    vi.mocked(campaignMediaApi.remove).mockRejectedValue(
      new APIError("This image is part of a published post and cannot be removed.", "MEDIA_ITEM_PUBLISHED", 409),
    );
    renderTray();
    const menu = await openMenu("Options for image 1, Desk");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this image?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove image" }));
    expect(
      await within(dialog).findByText("This image is part of a published post and cannot be removed."),
    ).toBeInTheDocument();
  });

  it("asks plainly, with no consequence line, for an unused image", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Desk")] });
    vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    renderTray();
    const menu = await openMenu("Options for image 1, Desk");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this image?" });
    expect(within(dialog).queryByText(/It is used by/)).toBeNull();
    expect(within(dialog).queryByRole("list")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove image" }));
    await waitFor(() => expect(campaignMediaApi.remove).toHaveBeenCalledWith("camp-1", "a"));
  });

  it("disables Remove on the featured image with the reason", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("f", "Hero")] });
    renderTray({ featuredUrl: "https://cdn/f.png", featuredAlt: "Hero" });
    const menu = await openMenu("Options for image 1, Hero");
    const remove = within(menu).getByRole("menuitem", { name: /Remove/ });
    expect(remove).toHaveAttribute("aria-disabled", "true");
    expect(remove).toHaveAccessibleDescription("Make another image featured first.");
    fireEvent.click(remove);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(within(menu).queryByRole("menuitem", { name: "Make featured image" })).toBeNull();
  });

  it("keeps Replace enabled when the AI generations are used up", async () => {
    vi.mocked(subscriptionsApi.getMe).mockResolvedValue(subscription(10, 10));
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Desk")] });
    renderTray({ imageRegenCount: 3 });
    const menu = await openMenu("Options for image 1, Desk");
    const replace = within(menu).getByRole("menuitem", { name: "Replace" });
    expect(replace).not.toHaveAttribute("aria-disabled");
  });

  it("makes another image featured and moves the tab", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("f", "Hero"), image("b", "Desk")] });
    vi.mocked(campaignsApi.patchImage).mockResolvedValue({ image_url: "https://cdn/b.png", image_alt: "Desk" });
    renderTray({ featuredUrl: "https://cdn/f.png", featuredAlt: "Hero" });
    const menu = await openMenu("Options for image 2, Desk");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Make featured image" }));
    await waitFor(() =>
      expect(campaignsApi.patchImage).toHaveBeenCalledWith("camp-1", { image_url: "https://cdn/b.png", image_alt: "Desk" }),
    );
    await waitFor(() => expect(onFeaturedChange).toHaveBeenCalledWith("https://cdn/b.png", "Desk"));
    expect(status()).toHaveTextContent("Featured image changed.");
  });

  it("saves alt text to the pool item", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Old")] });
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("a", "New"));
    renderTray();
    const menu = await openMenu("Options for image 1, Old");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Edit alt text" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit alt text" });
    const field = within(dialog).getByLabelText("Alt text");
    expect(field).toHaveValue("Old");
    fireEvent.change(field, { target: { value: "New" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(campaignMediaApi.patchAlt).toHaveBeenCalledWith("camp-1", "a", "New"));
    expect(campaignsApi.patchImage).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(status()).toHaveTextContent("Alt text saved.");
  });

  it("passes the Campaign status an alt text save returned up to the page (s24)", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Old")] });
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue({ ...image("a", "New"), campaign_status: "pending_approval" });
    const onCampaignChanged = vi.fn();
    renderTray({ onCampaignChanged });
    const menu = await openMenu("Options for image 1, Old");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Edit alt text" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit alt text" });
    fireEvent.change(within(dialog).getByLabelText("Alt text"), { target: { value: "New" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onCampaignChanged).toHaveBeenCalledWith("pending_approval"));
  });

  it("asks the page to read the Campaign status after a remove, whose answer has none (s24)", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Desk")] });
    vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    const onCampaignChanged = vi.fn();
    renderTray({ onCampaignChanged });
    const menu = await openMenu("Options for image 1, Desk");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this image?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove image" }));
    await waitFor(() => expect(onCampaignChanged).toHaveBeenCalledWith(null));
  });

  it("also saves the featured image's alt text to the Campaign", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("f", "Old")] });
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("f", "New"));
    vi.mocked(campaignsApi.patchImage).mockResolvedValue({ image_url: "https://cdn/f.png", image_alt: "New" });
    renderTray({ featuredUrl: "https://cdn/f.png", featuredAlt: "Old" });
    await trayItem("image-f");
    const menu = await openMenu("Options for image 1, Old");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Edit alt text" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit alt text" });
    fireEvent.change(within(dialog).getByLabelText("Alt text"), { target: { value: "New" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(campaignMediaApi.patchAlt).toHaveBeenCalledWith("camp-1", "f", "New"));
    await waitFor(() => expect(campaignsApi.patchImage).toHaveBeenCalledWith("camp-1", { image_alt: "New" }));
    await waitFor(() => expect(onFeaturedChange).toHaveBeenCalledWith("https://cdn/f.png", "New"));
  });

  it("replaces an image: swaps it into unpublished posts, moves featured, then removes the old one", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("old", "Hero"), image("b", "Desk")] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [
        leg("instagram", "carousel", ["b", "old"], "pending", { caption: "c", slides: [{ caption: "one" }, { caption: "two" }] }),
        leg("linkedin", "multi_image", ["old", "b"], "published"),
        leg("x", "multi_image", ["b"]),
      ],
    });
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new", null));
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(leg("instagram", "carousel", ["b", "new"]));
    vi.mocked(campaignsApi.patchImage).mockResolvedValue({ image_url: "https://cdn/new.png", image_alt: "Hero" });
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("new", "Hero"));
    vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    const onCampaignChanged = vi.fn();
    renderTray({ featuredUrl: "https://cdn/old.png", featuredAlt: "Hero", onCampaignChanged });
    await trayItem("image-old");
    await screen.findByText("Used in: Instagram Carousel, LinkedIn Multi-image");

    const menu = await openMenu("Options for image 1, Hero");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
    const file = new File(["png"], "new.png", { type: "image/png" });
    fireEvent.change(screen.getByTestId("media-tray-replace-image"), { target: { files: [file] } });

    await waitFor(() => expect(campaignMediaApi.remove).toHaveBeenCalledWith("camp-1", "old"));
    expect(campaignMediaApi.upload).toHaveBeenCalledWith("camp-1", file);
    expect(campaignMediaApi.setSelection).toHaveBeenCalledTimes(1);
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [
        { media_item_id: "b", caption: "one" },
        { media_item_id: "new", caption: "two" },
      ],
    });
    // The new image keeps the old one's alt text, in the pool and as the featured alt.
    expect(campaignMediaApi.patchAlt).toHaveBeenCalledWith("camp-1", "new", "Hero");
    expect(campaignsApi.patchImage).toHaveBeenCalledWith("camp-1", { image_url: "https://cdn/new.png", image_alt: "Hero" });
    expect(onFeaturedChange).toHaveBeenCalledWith("https://cdn/new.png", "Hero");
    // The swap and featured move happen before the old image goes.
    expect(vi.mocked(campaignMediaApi.setSelection).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(campaignMediaApi.remove).mock.invocationCallOrder[0],
    );
    expect(vi.mocked(campaignsApi.patchImage).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(campaignMediaApi.remove).mock.invocationCallOrder[0],
    );
    await waitFor(() => expect(status()).toHaveTextContent("new.png uploaded."));
    // The page learns that the posts changed, once.
    expect(onCampaignChanged.mock.calls).toEqual([[null]]);
  });

  it("tells the page about a Replace only when a post or the featured image changed", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("old", "Desk")] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [leg("instagram", "carousel", ["old"])] });
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new"));
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("new", "Desk"));
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValue(new Error("offline"));
    const onCampaignChanged = vi.fn();
    renderTray({ hasArticle: false, onCampaignChanged });
    const menu = await openMenu("Options for image 1, Desk");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
    fireEvent.change(screen.getByTestId("media-tray-replace-image"), {
      target: { files: [new File(["png"], "new.png", { type: "image/png" })] },
    });
    await waitFor(() => expect(status()).toHaveTextContent("new.png uploaded."));
    expect(onCampaignChanged).not.toHaveBeenCalled();
  });

  it("tells the page when a first image becomes the featured image", async () => {
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new"));
    vi.mocked(campaignsApi.patchImage).mockResolvedValue({ image_url: "https://cdn/new.png", image_alt: null });
    const onCampaignChanged = vi.fn();
    renderTray({ onCampaignChanged });
    await screen.findByText(EMPTY);
    fireEvent.change(screen.getByTestId("media-tray-add-input"), {
      target: { files: [new File(["png"], "new.png", { type: "image/png" })] },
    });
    await waitFor(() => expect(onCampaignChanged.mock.calls).toEqual([[null]]));
  });

  it("replaces a video with the existing resumable upload, naming the one it replaces", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1")]));
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue({ item: video("v2", { status: "pending" }), upload: {} as never });
    vi.mocked(uploadVideoResumable).mockResolvedValue(undefined);
    // On confirm the server swaps the posts to v2 and removes v1.
    vi.mocked(campaignVideosApi.confirm).mockImplementation(async () => {
      vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v2")]));
      return video("v2");
    });
    const onCampaignChanged = vi.fn();
    renderTray({ onCampaignChanged });
    const menu = await openMenu("Options for video 1, v1.mp4");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
    fireEvent.change(screen.getByTestId("media-tray-replace-video"), {
      target: { files: [new File(["mp4"], "v2.mp4", { type: "video/mp4" })] },
    });
    await waitFor(() =>
      expect(campaignVideosApi.startUpload).toHaveBeenCalledWith(
        "camp-1",
        expect.objectContaining({ filename: "v2.mp4", replaces_id: "v1" }),
      ),
    );
    await waitFor(() => expect(status()).toHaveTextContent(/v2\.mp4 uploaded\. Posts that used the earlier video now use this one\./));
    expect(onCampaignChanged.mock.calls).toEqual([[null]]);
  });

  it("offers Retry on a pending upload the server never checked, and checks it", async () => {
    const later = new Date(Date.now() + 5 * 24 * 60 * 60 * 1000).toISOString();
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("p", { status: "pending", expires_at: later })]));
    vi.mocked(campaignVideosApi.confirm).mockResolvedValue(video("p"));
    const onCampaignChanged = vi.fn();
    renderTray({ onCampaignChanged });
    expect(await screen.findByText("Upload not finished.")).toBeInTheDocument();
    expect(screen.queryByText("Upload failed.")).toBeNull();
    expect(screen.getByRole("button", { name: "Retry p.mp4" })).toBeInTheDocument();
    const menu = await openMenu("Options for video 1, p.mp4");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Retry" }));
    await waitFor(() => expect(campaignVideosApi.confirm).toHaveBeenCalledWith("camp-1", "p"));
    // The upload may have been a Replace, so the page reads the status.
    await waitFor(() => expect(onCampaignChanged.mock.calls).toEqual([[null]]));
  });
});

describe("MediaTray review fixes", () => {
  function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (err: unknown) => void;
    const promise = new Promise<T>((res, rej) => {
      resolve = res;
      reject = rej;
    });
    return { promise, resolve, reject };
  }

  it("disables Replace and Remove until the posts load, and names the reason when they fail", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockRejectedValue(new Error("down"));
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "Desk")] });
    renderTray();
    await waitFor(() => expect(campaignsApi.getPostFormats).toHaveBeenCalled());
    const menu = await openMenu("Options for image 1, Desk");
    await waitFor(() =>
      expect(within(menu).getByRole("menuitem", { name: /Replace/ })).toHaveAccessibleDescription(
        "Posts did not load. Refresh the page to try again.",
      ),
    );
    const replace = within(menu).getByRole("menuitem", { name: /Replace/ });
    expect(replace).toHaveAttribute("aria-disabled", "true");
    expect(within(menu).getByRole("menuitem", { name: /Remove/ })).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(replace);
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
  });

  it("reads the posts fresh right before swapping, not from the cache", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("old", "Desk")] });
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new", null));
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(leg("instagram", "carousel", ["new"]));
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("new", "Desk"));
    vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    renderTray({ hasArticle: false });
    await screen.findByText("Not used yet");
    // Since the page loaded, another tab put the image in a carousel.
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [leg("instagram", "carousel", ["old"])] });
    const menu = await openMenu("Options for image 1, Desk");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
    fireEvent.change(screen.getByTestId("media-tray-replace-image"), {
      target: { files: [new File(["png"], "new.png", { type: "image/png" })] },
    });
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
        items: [{ media_item_id: "new", caption: null }],
      }),
    );
  });

  it("runs replaces one at a time", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "A"), image("b", "B")] });
    const first = deferred<MediaItem>();
    vi.mocked(campaignMediaApi.upload).mockReturnValueOnce(first.promise).mockResolvedValueOnce(image("n2", null));
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("x", "x"));
    vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    renderTray({ hasArticle: false });
    await screen.findByText("2 items");
    await trayItem("image-b");
    for (const [name, file] of [["Options for image 1, A", "n1.png"], ["Options for image 2, B", "n2.png"]] as const) {
      const menu = await openMenu(name);
      fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
      fireEvent.change(screen.getByTestId("media-tray-replace-image"), {
        target: { files: [new File(["png"], file, { type: "image/png" })] },
      });
    }
    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 20));
    expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1);
    // The server lists a new image at once; until it does, the tray keeps looking.
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("n1", "x"), image("n2", null), image("b", "B")] });
    await act(async () => first.resolve(image("n1", null)));
    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(campaignMediaApi.remove).toHaveBeenCalledWith("camp-1", "b"));
  });

  it("shows what a Replace left undone when the featured image could not move", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("old", "Hero")] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [leg("linkedin", "feed")] });
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new", null));
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("new", "Hero"));
    vi.mocked(campaignsApi.patchImage).mockRejectedValue(new Error("down"));
    renderTray({ featuredUrl: "https://cdn/old.png", featuredAlt: "Hero" });
    await trayItem("image-old");
    await screen.findByText("Used in: LinkedIn");
    const menu = await openMenu("Options for image 1, Hero");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Replace" }));
    fireEvent.change(screen.getByTestId("media-tray-replace-image"), {
      target: { files: [new File(["png"], "new.png", { type: "image/png" })] },
    });
    const text = "The new image is in your posts, but the featured image did not change. Try again.";
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(status()).toHaveTextContent(text);
    // The old image is still featured, so it stays.
    expect(campaignMediaApi.remove).not.toHaveBeenCalled();
  });

  it("disables Generate image while the Campaign is being written, and an upload does not take the featured slot", async () => {
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("new", null));
    renderTray({ isGenerating: true });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Generate image" })).toHaveAccessibleDescription(
        "The Campaign is still being written. Generate an image once it is done.",
      ),
    );
    fireEvent.change(screen.getByTestId("media-tray-add-input"), {
      target: { files: [new File(["png"], "new.png", { type: "image/png" })] },
    });
    await waitFor(() => expect(status()).toHaveTextContent("new.png uploaded."));
    expect(campaignsApi.patchImage).not.toHaveBeenCalled();
  });

  it("lets the next upload take the featured slot when the first one's patch failed", async () => {
    vi.mocked(campaignMediaApi.upload).mockResolvedValueOnce(image("one", null)).mockResolvedValueOnce(image("two", null));
    vi.mocked(campaignsApi.patchImage)
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValueOnce({ image_url: "https://cdn/two.png", image_alt: "" });
    renderTray();
    const input = screen.getByTestId("media-tray-add-input");
    fireEvent.change(input, { target: { files: [new File(["png"], "one.png", { type: "image/png" })] } });
    await waitFor(() => expect(status()).toHaveTextContent("one.png uploaded."));
    fireEvent.change(input, { target: { files: [new File(["png"], "two.png", { type: "image/png" })] } });
    await waitFor(() => expect(campaignsApi.patchImage).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(onFeaturedChange).toHaveBeenCalledWith("https://cdn/two.png", null));
  });

  it("shows no monthly count on an unlimited plan", async () => {
    vi.mocked(subscriptionsApi.getMe).mockResolvedValue(subscription(999_999, 40));
    renderTray({ imageRegenCount: 1 });
    expect(await screen.findByText("2 of 3 left for this Campaign")).toBeInTheDocument();
    expect(screen.queryByText(/of 999999/)).toBeNull();
    expect(screen.getByRole("button", { name: "Generate image" })).not.toHaveAttribute("aria-disabled");
  });

  it("shows the Campaign's own count next to the monthly one once it is in play", async () => {
    renderTray({ imageRegenCount: 2 });
    expect(await screen.findByText("7 of 10 left this month, 1 of 3 for this Campaign")).toBeInTheDocument();
  });

  it("refreshes the page data after Generate image", async () => {
    vi.mocked(campaignsApi.regenerateImage).mockResolvedValue({ image_url: "https://cdn/gen.png", image_alt: "Gen", image_regen_count: 1 });
    renderTray();
    await screen.findByText("7 of 10 left");
    fireEvent.click(screen.getByRole("button", { name: "Generate image" }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  describe("two rows", () => {
    let width = 360;
    const original = globalThis.ResizeObserver;
    beforeEach(() => {
      width = 360;
      globalThis.ResizeObserver = class {
        constructor(private cb: ResizeObserverCallback) {}
        observe() {
          this.cb([{ contentRect: { width } } as ResizeObserverEntry], this as unknown as ResizeObserver);
        }
        unobserve() {}
        disconnect() {}
      } as unknown as typeof ResizeObserver;
    });
    afterEach(() => {
      globalThis.ResizeObserver = original;
    });

    it("measures the list when it first appears after an empty tray", async () => {
      const list = deferred<{ items: MediaItem[] }>();
      vi.mocked(campaignMediaApi.list).mockReturnValue(list.promise);
      renderTray();
      await act(async () => list.resolve({ items: Array.from({ length: 10 }, (_, i) => image(`i${i}`, `Photo ${i}`)) }));
      const ul = await screen.findByRole("list", { name: "Campaign media" });
      // 360px holds 3 columns: two rows are 6 items.
      await waitFor(() => expect(within(ul).getAllByRole("listitem")).toHaveLength(6));
      expect(screen.getByRole("button", { name: "Show all 10" })).toBeInTheDocument();
    });

    it("counts the generating tile in the two rows and always shows a local upload", async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: Array.from({ length: 10 }, (_, i) => image(`i${i}`, `Photo ${i}`)) });
      renderTray({ isGenerating: true });
      const ul = await screen.findByRole("list", { name: "Campaign media" });
      await waitFor(() => expect(within(ul).getAllByRole("listitem")).toHaveLength(6));
      const big = new File(["x"], "big.png", { type: "image/png" });
      Object.defineProperty(big, "size", { value: 6 * 1024 * 1024 });
      fireEvent.change(screen.getByTestId("media-tray-add-input"), { target: { files: [big] } });
      // The failed upload and its Retry show while collapsed.
      expect(await screen.findByRole("button", { name: "Retry big.png" })).toBeInTheDocument();
      expect(within(ul).getAllByRole("listitem")).toHaveLength(6);
    });
  });

  it("moves focus to the next item's menu after Remove", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "A"), image("b", "B")] });
    vi.mocked(campaignMediaApi.remove).mockImplementation(async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("b", "B")] });
    });
    renderTray();
    const menu = await openMenu("Options for image 1, A");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this image?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove image" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Options for image 1, B" })).toHaveFocus());
  });

  it("moves focus to the heading after removing the last item", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("a", "A")] });
    vi.mocked(campaignMediaApi.remove).mockImplementation(async () => {
      vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [] });
    });
    renderTray();
    const menu = await openMenu("Options for image 1, A");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this image?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove image" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Media" })).toHaveFocus());
  });

  it("announces a repeated message again, as a new line", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("f", "Hero"), image("b", "Desk")] });
    vi.mocked(campaignsApi.patchImage).mockRejectedValue(new (await import("@/lib/api")).APIError("Try later.", "X", 500));
    renderTray({ featuredUrl: "https://cdn/f.png", featuredAlt: "Hero" });
    for (let i = 0; i < 2; i += 1) {
      const menu = await openMenu("Options for image 2, Desk");
      fireEvent.click(within(menu).getByRole("menuitem", { name: "Make featured image" }));
      await waitFor(() => expect(campaignsApi.patchImage).toHaveBeenCalledTimes(i + 1));
      await waitFor(() => expect(within(status()).getAllByText("Try later.")).toHaveLength(i + 1));
    }
  });

  it("announces a multi-file drop once at the start and once with a summary", async () => {
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(image("n", null));
    renderTray({ hasArticle: false });
    await screen.findByText(EMPTY);
    const big = new File(["x"], "big.png", { type: "image/png" });
    Object.defineProperty(big, "size", { value: 6 * 1024 * 1024 });
    fireEvent.drop(screen.getByRole("region", { name: "Media" }), {
      dataTransfer: {
        files: [new File(["a"], "a.png", { type: "image/png" }), new File(["b"], "b.png", { type: "image/png" }), big],
      },
    });
    await waitFor(() => expect(status()).toHaveTextContent("2 files uploaded, 1 failed."));
    const lines = within(status()).getAllByText(/./).map((p) => p.textContent);
    expect(lines).toEqual(["Uploading 3 files.", "2 files uploaded, 1 failed."]);
  });

  it("keeps the browser from opening a file dropped on a read-only tray, with no drop state", async () => {
    renderTray({ readOnly: true });
    const tray = screen.getByRole("region", { name: "Media" });
    const over = fireEvent.dragOver(tray, { dataTransfer: { files: [] } });
    expect(over).toBe(false);
    expect(tray).not.toHaveAttribute("data-dragging");
    const file = new File(["png"], "a.png", { type: "image/png" });
    expect(fireEvent.drop(tray, { dataTransfer: { files: [file] } })).toBe(false);
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
  });

  it("keeps the drop state while the pointer moves onto a child", async () => {
    renderTray();
    const tray = screen.getByRole("region", { name: "Media" });
    fireEvent.dragOver(tray);
    expect(tray).toHaveAttribute("data-dragging", "true");
    const leave = (to: Element) => {
      const event = createEvent.dragLeave(tray);
      Object.defineProperty(event, "relatedTarget", { value: to });
      fireEvent(tray, event);
    };
    leave(screen.getByRole("heading", { name: "Media" }));
    expect(tray).toHaveAttribute("data-dragging", "true");
    leave(document.body);
    expect(tray).not.toHaveAttribute("data-dragging");
  });

  it("refuses the videos over the Campaign's limit up front, counting uploads in flight", async () => {
    const limits = { ...videoList().upload_limits, max_items: 2 };
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ ...videoList([video("v1")]), upload_limits: limits });
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue({ item: video("nv", { status: "pending" }), upload: {} as never });
    vi.mocked(uploadVideoResumable).mockImplementation(() => new Promise(() => {}));
    renderTray();
    await trayItem("video-v1");
    const files = ["a.mp4", "b.mp4", "c.mp4"].map((n) => new File(["mp4"], n, { type: "video/mp4" }));
    fireEvent.drop(screen.getByRole("region", { name: "Media" }), { dataTransfer: { files } });
    await waitFor(() => expect(screen.getAllByText(MAX_VIDEOS)).toHaveLength(2));
    await waitFor(() => expect(campaignVideosApi.startUpload).toHaveBeenCalledTimes(1));
  });

  it("keeps a just-confirmed video's tile until the list shows it ready, never Upload failed.", async () => {
    const later = new Date(Date.now() + 5 * 24 * 60 * 60 * 1000).toISOString();
    vi.mocked(campaignVideosApi.startUpload).mockResolvedValue({ item: video("nv", { status: "pending", expires_at: later }), upload: {} as never });
    vi.mocked(uploadVideoResumable).mockResolvedValue(undefined);
    vi.mocked(campaignVideosApi.confirm).mockImplementation(async () => {
      // The next list still has it pending (a slow read).
      vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("nv", { status: "pending", expires_at: later })]));
      return video("nv");
    });
    renderTray();
    await screen.findByText(EMPTY);
    fireEvent.drop(screen.getByRole("region", { name: "Media" }), {
      dataTransfer: { files: [new File(["mp4"], "clip.mp4", { type: "video/mp4" })] },
    });
    await waitFor(() => expect(status()).toHaveTextContent("clip.mp4 uploaded."));
    await waitFor(() => expect(campaignVideosApi.list).toHaveBeenCalledTimes(2));
    expect(screen.queryByText("Upload failed.")).toBeNull();
    expect(screen.queryByText("Upload not finished.")).toBeNull();
    expect(screen.getByText("Processing")).toBeInTheDocument();
  });

  it("states the video rules and the rights line when the client has a video format", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ ...videoList(), formats: [{} as never] });
    renderTray();
    expect(
      await screen.findByText(
        "Videos: MP4 or MOV, up to 1 GB. Use only music and sound you have the rights to. Platforms can mute or remove a video with sound you do not own.",
      ),
    ).toBeInTheDocument();
    // How long videos are kept has its own line, in ink, read with the button.
    const kept = "We delete videos 7 days after they are posted. Keep your own copy.";
    expect(screen.getByText(kept)).toHaveClass("text-ink");
    expect(screen.getByRole("button", { name: "Add media" })).toHaveAccessibleDescription(kept);
  });

  it("shows skeleton tiles while loading and Videos did not load. with Try again on error", async () => {
    const list = deferred<VideoAssetListResponse>();
    vi.mocked(campaignVideosApi.list).mockReturnValueOnce(list.promise);
    const { container } = renderTray();
    expect(container.querySelector("[data-skeleton-group]")).not.toBeNull();
    await act(async () => list.reject(new Error("down")));
    expect(await screen.findByText("Videos did not load.")).toBeInTheDocument();
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video("v1")]));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await trayItem("video-v1");
  });

  it("says the billing cycle's generations are used, with See plans, when generation was skipped", async () => {
    renderTray({ jobErrorDetails: "Image generation skipped: limit reached" });
    expect(await screen.findByText(/You have used this billing cycle's image generations\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
  });

  it("says generation failed when it did", async () => {
    renderTray({ jobErrorDetails: "Image generation failed: timeout" });
    expect(await screen.findByText("Image generation failed. The article and posts are complete.")).toBeInTheDocument();
  });

  it("keeps the alt dialog open after a half save and redoes only the featured part", async () => {
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [image("f", "Old")] });
    vi.mocked(campaignMediaApi.patchAlt).mockResolvedValue(image("f", "New"));
    vi.mocked(campaignsApi.patchImage)
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValueOnce({ image_url: "https://cdn/f.png", image_alt: "New" });
    renderTray({ featuredUrl: "https://cdn/f.png", featuredAlt: "Old" });
    await trayItem("image-f");
    const menu = await openMenu("Options for image 1, Old");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Edit alt text" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit alt text" });
    fireEvent.change(within(dialog).getByLabelText("Alt text"), { target: { value: "New" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(
      await within(dialog).findByText("Alt text saved on the image, but not on the featured image. Try again."),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.patchAlt).toHaveBeenCalledTimes(1);
    expect(campaignsApi.patchImage).toHaveBeenCalledTimes(2);
  });
});
