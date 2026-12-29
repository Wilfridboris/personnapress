import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { DestinationCardMedia, PostMediaSavedContext } from "@/components/campaigns/DestinationCardMedia";
import { APIError, campaignMediaApi, campaignVideosApi } from "@/lib/api";
import type { CampaignPostFormatState, VideoAsset } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignsApi: { getPostFormats: vi.fn(), patchImage: vi.fn() },
  campaignMediaApi: { list: vi.fn(), upload: vi.fn(), setSelection: vi.fn(), patchAlt: vi.fn(), remove: vi.fn() },
  campaignVideosApi: { list: vi.fn(), startUpload: vi.fn(), confirm: vi.fn(), remove: vi.fn() },
  APIError: class APIError extends Error {
    status: number;
    constructor(message: string, code = "ERR", status = 0) {
      void code;
      super(message);
      this.status = status;
    }
  },
}));

vi.mock("@/lib/videoUpload", async (orig) => ({
  ...(await orig<typeof import("@/lib/videoUpload")>()),
  uploadVideoResumable: vi.fn(async () => undefined),
  readVideoFacts: vi.fn(async () => null),
}));

const images = [
  { id: "m1", url: "https://example.test/1.png", alt: "First", media_type: "image", position: 0, created_at: "" },
  { id: "m2", url: "https://example.test/2.png", alt: "Second", media_type: "image", position: 1, created_at: "" },
  { id: "m3", url: "https://example.test/3.png", alt: "Third", media_type: "image", position: 2, created_at: "" },
];

function video(extra: Partial<VideoAsset>): VideoAsset {
  return {
    id: "v1",
    status: "ready",
    url: "https://example.test/v.mp4",
    filename: "clip.mp4",
    created_at: "",
    expires_at: null,
    metadata: { duration_seconds: 130 } as VideoAsset["metadata"],
    fits: [],
    ...extra,
  };
}

const videoList = (items: VideoAsset[]) => ({
  items,
  upload_limits: { max_bytes: 1, containers: [], container_summary: "", mime_types: ["video/mp4"], extensions: [".mp4"], max_items: 5 },
  formats: [],
});

function carousel(extra: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "carousel",
    available_formats: ["feed", "carousel"],
    locked: false,
    media_refs: ["m1", "m2", "m3"],
    media_limits: { min_items: 2, max_items: 10, slide_caption_max_chars: 1000 },
    content: { caption: "Post", slides: [{ caption: "alt 1" }, { caption: "" }, { caption: "" }] },
    ...extra,
  };
}

function renderMedia(state: CampaignPostFormatState, slides: Record<string, string> = {}, onSlideChange = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const wrap = (ui: ReactNode) => <QueryClientProvider client={client}>{ui}</QueryClientProvider>;
  return render(
    wrap(
      <DestinationCardMedia
        campaignId="camp-1"
        platformName={state.platform === "facebook_page" ? "Facebook" : "Instagram"}
        state={state}
        slides={slides}
        onSlideChange={onSlideChange}
      />,
    ),
  );
}

describe("DestinationCardMedia (s21)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: images } as never);
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([]) as never);
  });

  it("lists the post's media in order with Move earlier, Move later and Remove from post", async () => {
    renderMedia(carousel());
    const list = await screen.findByRole("list", { name: "Media in the Instagram Carousel, in order" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(await within(rows[0]).findByText("First")).toBeInTheDocument();
    expect(within(rows[0]).getByRole("button", { name: "Move earlier: image 1" })).toBeDisabled();
    expect(within(rows[2]).getByRole("button", { name: "Move later: image 3" })).toBeDisabled();
    expect(within(rows[1]).getByRole("button", { name: "Remove from post: image 2" })).toBeEnabled();
    // Instagram Carousel publishes per-image alt text.
    expect(within(rows[0]).getByLabelText("Alt text for image 1")).toHaveValue("alt 1");
  });

  it("saves the new order at once when the first image moves later, keeping each caption", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(carousel({ media_refs: ["m2", "m1", "m3"] }) as never);
    renderMedia(carousel());
    fireEvent.click(await screen.findByRole("button", { name: "Move later: image 1" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
        items: [{ media_item_id: "m2" }, { media_item_id: "m1", caption: "alt 1" }, { media_item_id: "m3" }],
      }),
    );
  });

  it("passes the Campaign status a media save returned up to the page (s24)", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(
      carousel({ media_refs: ["m2", "m1", "m3"], campaign_status: "pending_approval" }) as never,
    );
    const onMediaSaved = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const state = carousel();
    render(
      <QueryClientProvider client={client}>
        <PostMediaSavedContext.Provider value={onMediaSaved}>
          <DestinationCardMedia campaignId="camp-1" platformName="Instagram" state={state} slides={{}} onSlideChange={vi.fn()} />
        </PostMediaSavedContext.Provider>
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Move later: image 1" }));
    await waitFor(() => expect(onMediaSaved).toHaveBeenCalledWith("instagram", "pending_approval"));
  });

  it("keeps the saved order and shows the error when the save fails", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValue(new APIError("This post is publishing.", "X", 409));
    renderMedia(carousel());
    fireEvent.click(await screen.findByRole("button", { name: "Move later: image 1" }));
    expect(await screen.findByText("This post is publishing.")).toBeInTheDocument();
    const rows = within(screen.getByRole("list", { name: /in order/ })).getAllByRole("listitem");
    expect(within(rows[0]).getByText("First")).toBeInTheDocument();
  });

  it("says that the chosen video was deleted, and asks nothing more about it (Story 36-9)", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(
      videoList([video({ status: "removed", url: null, removed_at: "2027-01-09T17:00:00Z" })]) as never,
    );
    const { container } = renderMedia({
      platform: "instagram",
      post_format: "reel",
      available_formats: ["feed", "reel"],
      locked: false,
      media_refs: ["v1"],
      content: { caption: "Post", share_to_feed: true },
      trial: null,
      takes_cover: true,
      cover_media_id: "m1",
      cover_offset_ms: 4200,
    });
    expect(await screen.findByText("Deleted on 9 Jan 2027. Press Choose from media to upload it again or pick another video.")).toBeInTheDocument();
    expect(container.querySelector('[data-media-thumb="removed"]')).not.toBeNull();
    // No cover, Trial Reel or feed choice, and no fit: only another video helps.
    expect(screen.queryByRole("button", { name: /cover/i })).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByText(/is checked when you publish/)).toBeNull();
    expect(screen.getByRole("button", { name: "Choose from media" })).toBeEnabled();
    // The picker shows it, with the reason and not chosen, and says that videos are not kept.
    fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: /clip\.mp4/ })).toHaveAttribute("aria-pressed", "false");
    expect(within(dialog).getByText("Nothing chosen.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Upload new" })).toHaveAccessibleDescription(
      "We delete videos 7 days after they are posted. Keep your own copy.",
    );
    expect(within(dialog).getByText("We delete videos 7 days after they are posted. Keep your own copy.")).toBeInTheDocument();
    expect(within(dialog).getByText("Deleted")).toBeInTheDocument();
  });

  describe("a new upload for a post whose video was deleted (Story 36-9)", () => {
    const reel: CampaignPostFormatState = {
      platform: "instagram", post_format: "reel", available_formats: ["feed", "reel"], locked: false,
      media_refs: ["v1"], content: { caption: "Post" },
    };
    const gone = video({ status: "removed", url: null, removed_at: "2027-01-09T17:00:00Z" });
    const fresh = video({ id: "v9", filename: "again.mp4" });
    let finish: () => void;

    async function uploadInPicker() {
      vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([gone]) as never);
      vi.mocked(campaignVideosApi.startUpload).mockResolvedValue({ item: { id: "v9" }, upload: {} } as never);
      vi.mocked(campaignVideosApi.confirm).mockImplementation(
        () =>
          new Promise((resolve) => {
            finish = () => {
              vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([gone, fresh]) as never);
              resolve(fresh as never);
            };
          }),
      );
      vi.mocked(campaignMediaApi.setSelection).mockResolvedValue({ ...reel, media_refs: ["v9"] } as never);
      renderMedia(reel);
      await screen.findByText(/^Deleted on/);
      fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByTestId("media-picker-upload-input"), {
        target: { files: [new File(["x"], "again.mp4", { type: "video/mp4" })] },
      });
      await waitFor(() => expect(campaignVideosApi.confirm).toHaveBeenCalled());
      return dialog;
    }

    it("chooses it once it is ready, and Save puts it in the post", async () => {
      const dialog = await uploadInPicker();
      finish();
      const tile = await within(dialog).findByRole("button", { name: /again\.mp4/ });
      await waitFor(() => expect(tile).toHaveAttribute("aria-pressed", "true"));
      fireEvent.click(within(dialog).getByRole("button", { name: "Save media" }));
      await waitFor(() =>
        expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", { items: [{ media_item_id: "v9" }] }),
      );
    });

    it("leaves the post alone, without an error, when the picker is closed", async () => {
      const dialog = await uploadInPicker();
      fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      const reads = vi.mocked(campaignVideosApi.list).mock.calls.length;
      finish();
      await waitFor(() => expect(vi.mocked(campaignVideosApi.list).mock.calls.length).toBeGreaterThan(reads));
      expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.getByRole("button", { name: "Choose from media" })).toBeEnabled();
    });
  });

  it("only shows the media while nobody knows whether the post went out (Story 36-9)", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue(videoList([video({})]) as never);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <DestinationCardMedia
          campaignId="camp-1"
          platformName="Instagram"
          state={{
            platform: "instagram", post_format: "reel", available_formats: ["feed", "reel"], locked: false,
            media_refs: ["v1"], content: { caption: "Post", share_to_feed: true }, trial: null, takes_cover: true,
          }}
          slides={{}}
          onSlideChange={vi.fn()}
          resultUnknown
        />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("clip.mp4")).toBeInTheDocument();
    expect(
      screen.getByText("This post may already be live. Its media can change once you have answered above."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("says nothing about videos in the picker of a format that takes images only (Story 36-9)", async () => {
    renderMedia(carousel());
    fireEvent.click(await screen.findByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText(/We delete videos/)).toBeNull();
  });

  it("disables a video that is too long for a Facebook Reel, with the backend message", async () => {
    const message = "This video is 2 min 10 s long. Facebook Reels can be at most 1 min 30 s long.";
    vi.mocked(campaignVideosApi.list).mockResolvedValue(
      videoList([
        video({ id: "v1", filename: "long.mp4", fits: [{ platform: "facebook_page", post_format: "reel", label: "Facebook Reel", fits: false, messages: [message], blocker: null }] }),
        video({ id: "v2", filename: "short.mp4", fits: [{ platform: "facebook_page", post_format: "reel", label: "Facebook Reel", fits: true, messages: [], blocker: null }] }),
      ]) as never,
    );
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue({} as never);
    const reel: CampaignPostFormatState = {
      platform: "facebook_page",
      post_format: "reel",
      available_formats: ["feed", "reel"],
      locked: false,
      media_refs: [],
      content: { caption: "" },
    };
    renderMedia(reel);
    fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog", { name: "Choose media for Facebook Reel" });

    const long = await within(dialog).findByRole("button", { name: /long\.mp4/ });
    expect(long).toHaveAttribute("aria-disabled", "true");
    expect(within(dialog).getByText(message)).toBeInTheDocument();
    // An image is refused for its kind.
    expect(within(dialog).getAllByText("A Reel needs a video.")).toHaveLength(3);

    fireEvent.click(long);
    expect(long).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(within(dialog).getByRole("button", { name: /short\.mp4/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save media" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "facebook_page", {
        items: [{ media_item_id: "v2" }],
      }),
    );
  });

  it("refuses more images once the Carousel is full, with the limit from the backend", async () => {
    const full = carousel({ media_limits: { min_items: 2, max_items: 3 } });
    vi.mocked(campaignMediaApi.list).mockResolvedValue({
      items: [...images, { ...images[0], id: "m4", alt: "Fourth" }],
    } as never);
    renderMedia(full);
    fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByRole("button", { name: /Fourth/ })).toHaveAttribute("aria-disabled", "true");
    expect(within(dialog).getByText("A Carousel holds up to 3 images.")).toBeInTheDocument();
  });

  it("uploads a new image through the Media tray path and chooses it once Media lists it", async () => {
    const added = { id: "m9", url: "https://example.test/9.png", alt: null, media_type: "image", position: 3, created_at: "" };
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(added as never);
    vi.mocked(campaignMediaApi.list)
      .mockResolvedValueOnce({ items: images } as never)
      .mockResolvedValue({ items: [...images, added] } as never);
    renderMedia(carousel());
    fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("button", { name: /First/ });

    const file = new File(["x"], "new.png", { type: "image/png" });
    fireEvent.change(within(dialog).getByTestId("media-picker-upload-input"), { target: { files: [file] } });

    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledWith("camp-1", file));
    const fresh = await within(dialog).findByRole("button", { name: /Image 4/ });
    await waitFor(() => expect(fresh).toHaveAttribute("aria-pressed", "true"));
  });

  function pendingUpload() {
    const added = { id: "m9", url: "https://example.test/9.png", alt: null, media_type: "image", position: 3, created_at: "" };
    let finish: (value: unknown) => void = () => undefined;
    vi.mocked(campaignMediaApi.upload).mockReturnValue(new Promise((resolve) => (finish = resolve)) as never);
    vi.mocked(campaignMediaApi.list)
      .mockResolvedValueOnce({ items: images } as never)
      .mockResolvedValue({ items: [...images, added] } as never);
    return { added, finish: () => finish(added) };
  }

  async function startUpload() {
    fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("button", { name: /First/ });
    const file = new File(["x"], "new.png", { type: "image/png" });
    fireEvent.change(within(dialog).getByTestId("media-picker-upload-input"), { target: { files: [file] } });
    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalled());
    return dialog;
  }

  it("adds an upload to the post when it becomes ready after the picker was saved", async () => {
    const upload = pendingUpload();
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(carousel() as never);
    renderMedia(carousel());
    const dialog = await startUpload();
    fireEvent.click(within(dialog).getByRole("button", { name: "Save media" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    upload.finish();

    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenLastCalledWith("camp-1", "instagram", {
        items: [
          { media_item_id: "m1", caption: "alt 1" },
          { media_item_id: "m2" },
          { media_item_id: "m3" },
          { media_item_id: "m9" },
        ],
      }),
    );
  });

  it("adds nothing when the picker is cancelled while an upload runs", async () => {
    const upload = pendingUpload();
    renderMedia(carousel());
    const dialog = await startUpload();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    upload.finish();
    await waitFor(() => expect(campaignMediaApi.list).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
  });

  it("never swaps a single-item post's item for an upload that lands after Save", async () => {
    const upload = pendingUpload();
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue({} as never);
    // Media limits are absent here: a Story is single-item all the same.
    const story = carousel({ post_format: "story", media_refs: ["m1"], media_limits: null, content: {} });
    renderMedia(story);
    const dialog = await startUpload();
    fireEvent.click(within(dialog).getByRole("button", { name: "Save media" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    upload.finish();
    await waitFor(() => expect(campaignMediaApi.list).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 50));
    for (const call of vi.mocked(campaignMediaApi.setSelection).mock.calls) {
      expect(call[2]).toEqual({ items: [{ media_item_id: "m1" }] });
    }
  });

  it("does not choose a ready upload the full Carousel cannot take", async () => {
    const upload = pendingUpload();
    renderMedia(carousel({ media_limits: { min_items: 2, max_items: 3 } }));
    const dialog = await startUpload();
    upload.finish();
    const fresh = await within(dialog).findByRole("button", { name: /Image 4/ });
    await waitFor(() => expect(within(dialog).getByText("A Carousel holds up to 3 images.")).toBeInTheDocument());
    expect(fresh).toHaveAttribute("aria-pressed", "false");
    expect(fresh).toHaveAttribute("aria-disabled", "true");
  });

  it("shows items in the post that Media no longer lists, and takes them out", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue({} as never);
    renderMedia(carousel({ media_refs: ["m1", "gone", "m2"] }));
    fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    const unlisted = await within(dialog).findByRole("list", { name: "Not in Media" });
    expect(within(unlisted).getByText("Item 2 is no longer in Media.")).toBeInTheDocument();
    fireEvent.click(within(unlisted).getByRole("button", { name: "Take out item 2" }));
    expect(within(dialog).queryByRole("list", { name: "Not in Media" })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Save media" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
        items: [{ media_item_id: "m1", caption: "alt 1" }, { media_item_id: "m2" }],
      }),
    );
  });

  it("labels the Media heading as a level 4 heading and gives each alt field its label id", async () => {
    renderMedia(carousel());
    expect(screen.getByRole("heading", { level: 4, name: "Media" })).toBeInTheDocument();
    const alt = await screen.findByLabelText("Alt text for image 1");
    expect(alt.id).toBeTruthy();
    expect(document.querySelector(`label[for="${alt.id}"]`)).toHaveTextContent("Alt text for image 1");
  });

  it("reports a video upload waiting so the card can lock its format", async () => {
    vi.mocked(campaignVideosApi.startUpload).mockReturnValue(new Promise(() => undefined) as never);
    const onWaiting = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const reel: CampaignPostFormatState = {
      platform: "instagram",
      post_format: "reel",
      available_formats: ["feed", "reel"],
      locked: false,
      media_refs: [],
      content: {},
    };
    render(
      <QueryClientProvider client={client}>
        <DestinationCardMedia campaignId="camp-1" platformName="Instagram" state={reel} slides={{}} onSlideChange={vi.fn()} onVideoWaitingChange={onWaiting} />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(onWaiting).toHaveBeenLastCalledWith(false));
    fireEvent.click(screen.getByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    const file = new File(["x"], "clip.mp4", { type: "video/mp4" });
    fireEvent.change(within(dialog).getByTestId("media-picker-upload-input"), { target: { files: [file] } });
    await waitFor(() => expect(onWaiting).toHaveBeenLastCalledWith(true));
  });
});
