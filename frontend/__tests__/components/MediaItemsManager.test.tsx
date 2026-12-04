import { describe, it, expect, vi, beforeEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MediaItemsManager } from "@/components/campaigns/MediaItemsManager";
import { useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { campaignMediaApi, campaignsApi, campaignVideosApi } from "@/lib/api";
import type { CampaignPostFormatState, MediaItem } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    getPostFormats: vi.fn(),
  },
  campaignMediaApi: {
    list: vi.fn(),
    upload: vi.fn(),
    remove: vi.fn(),
    setSelection: vi.fn(),
  },
  campaignVideosApi: {
    list: vi.fn(),
  },
  APIError: class APIError extends Error {},
}));

const mockAddToast = vi.fn();
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: typeof mockAddToast }) => unknown) =>
    selector({ addToast: mockAddToast }),
}));

function pool(...ids: string[]): MediaItem[] {
  return ids.map((id, i) => ({
    id,
    url: `https://cdn.example.com/${id}.png`,
    alt: `Photo ${id}`,
    media_type: "image",
    position: i,
    created_at: "2026-11-30T00:00:00",
  }));
}

function igState(refs: string[], overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "carousel",
    available_formats: ["feed", "carousel"],
    locked: false,
    status: "pending",
    content: { caption: "Post caption", slides: refs.map(() => ({ caption: null })) },
    validation: { valid: true, messages: [] },
    media_refs: refs,
    media_limits: { min_items: 2, max_items: 20 },
    // Story 28.3: Instagram Carousel publishes.
    publish_ready: true,
    ...overrides,
  };
}

/** Reads the leg from the post-formats query, as the composer does. */
function Harness({ readOnly = false, platform = "instagram" }: { readOnly?: boolean; platform?: string }) {
  const { data } = useCampaignPostFormats("camp-1");
  const state = data?.posts.find((p) => p.platform === platform);
  if (!state) return <p>loading</p>;
  return (
    <MediaItemsManager
      campaignId="camp-1"
      platform={platform}
      platformLabel={platform === "x" ? "X" : "Instagram"}
      formatState={state}
      readOnly={readOnly}
    />
  );
}

function renderHarness(ui: ReactNode = <Harness />) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function orderedImageAlts() {
  const list = screen.getByRole("list", { name: "Ordered images for Instagram" });
  return within(list)
    .getAllByRole("img")
    .map((img) => img.getAttribute("alt"));
}

describe("MediaItemsManager", () => {
  let serverRefs: string[];
  let serverSlideCaptions: (string | null)[];
  let serverCaption: string;

  function serverState() {
    return igState(serverRefs, {
      content: { caption: serverCaption, slides: serverSlideCaptions.map((caption) => ({ caption })) },
    });
  }

  function setServer(refs: string[]) {
    serverRefs = refs;
    serverSlideCaptions = refs.map(() => null);
  }

  beforeEach(() => {
    vi.clearAllMocks();
    setServer(["a", "b"]);
    serverCaption = "Post caption";
    vi.mocked(campaignsApi.getPostFormats).mockImplementation(async () => ({
      posts: [serverState()],
    }));
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: pool("a", "b", "c") });
    vi.mocked(campaignMediaApi.setSelection).mockImplementation(async (_id, _platform, body) => {
      serverRefs = body.items.map((i) => i.media_item_id);
      serverSlideCaptions = body.items.map((i) => i.caption ?? null);
      if (body.caption !== undefined) serverCaption = body.caption;
      return serverState();
    });
  });

  it("shows the selection in media_refs order with the API count range", async () => {
    renderHarness();
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo a", "Photo b"]));
    expect(screen.getByTestId("media-count")).toHaveTextContent(
      "2 images selected. Instagram Carousel takes 2 to 20 images.",
    );
    expect(screen.queryByText(/publishing is not available yet/)).not.toBeInTheDocument();
  });

  it("notes when the API reports the format is not publishable yet", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockImplementation(async () => ({
      posts: [igState(serverRefs, { publish_ready: false })],
    }));
    renderHarness();
    expect(await screen.findByText(/Instagram Carousel publishing is not available yet/)).toBeInTheDocument();
  });

  it("moves an image down with the keyboard and saves the new order", async () => {
    const user = userEvent.setup();
    renderHarness();
    const moveDown = await screen.findByRole("button", { name: "Move image 1 down" });
    moveDown.focus();
    await user.keyboard("{Enter}");

    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo b", "Photo a"]));
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [{ media_item_id: "b" }, { media_item_id: "a" }],
      caption: "Post caption",
    });
    expect(screen.getByText("Image moved to position 2 of 2.")).toBeInTheDocument();
  });

  it("moves an image up with a pointer click", async () => {
    renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Move image 2 up" }));
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo b", "Photo a"]));
  });

  it("disables Move up on the first image and Move down on the last", async () => {
    renderHarness();
    expect(await screen.findByRole("button", { name: "Move image 1 up" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move image 2 down" })).toBeDisabled();
  });

  it("removes an image from the post and reports the minimum", async () => {
    renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Remove image 1 from the post" }));
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo b"]));
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [{ media_item_id: "b" }],
      caption: "Post caption",
    });
    expect(screen.getByTestId("media-count")).toHaveTextContent(
      "Add 1 more image to reach the minimum.",
    );
  });

  it("adds a campaign image to the end of the post", async () => {
    renderHarness();
    const addA = await screen.findByRole("button", { name: "Add Photo a to the post" });
    expect(addA).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Add Photo c to the post" }));
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo a", "Photo b", "Photo c"]));
  });

  it("saves alt text and post text with the current order", async () => {
    renderHarness();
    const slide = await screen.findByLabelText("Alt text for image 2 (optional)");
    fireEvent.change(slide, { target: { value: "Step two" } });
    fireEvent.change(screen.getByLabelText("Post text"), { target: { value: "New caption" } });
    fireEvent.click(screen.getByRole("button", { name: "Save post and image text" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
        items: [{ media_item_id: "a" }, { media_item_id: "b", caption: "Step two" }],
        caption: "New caption",
      }),
    );
  });

  it("uploads images into the campaign pool", async () => {
    vi.mocked(campaignMediaApi.upload).mockResolvedValue(pool("d")[0]);
    const user = userEvent.setup();
    const { container } = renderHarness();
    await screen.findByText("Upload images");
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(["png"], "d.png", { type: "image/png" });
    await user.upload(input, file);
    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledWith("camp-1", file, undefined));
    expect(await screen.findByText("1 image uploaded to the campaign.")).toBeInTheDocument();
  });

  it("keeps the saved order after a reload", async () => {
    const first = renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Move image 1 down" }));
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo b", "Photo a"]));
    first.unmount();

    renderHarness();
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo b", "Photo a"]));
  });

  it("shows the selection without controls in read-only mode", async () => {
    renderHarness(<Harness readOnly />);
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo a", "Photo b"]));
    expect(screen.queryByRole("button", { name: /Move image/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Upload images")).not.toBeInTheDocument();
  });

  it("surfaces a save error as a toast", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(new Error("nope"));
    renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Move image 1 down" }));
    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith("The images could not be saved.", "error"),
    );
    expect(orderedImageAlts()).toEqual(["Photo a", "Photo b"]);
  });

  // Review fixes (Story 28.2 review).

  it("auto-saves edited image text when focus leaves the field", async () => {
    renderHarness();
    const slide = await screen.findByLabelText("Alt text for image 1 (optional)");
    fireEvent.change(slide, { target: { value: "First step" } });
    fireEvent.blur(slide);
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
        items: [{ media_item_id: "a", caption: "First step" }, { media_item_id: "b" }],
        caption: "Post caption",
      }),
    );
  });

  it("does not auto-save unchanged image text on blur", async () => {
    renderHarness();
    const slide = await screen.findByLabelText("Alt text for image 1 (optional)");
    fireEvent.blur(slide);
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
  });

  it("blocks saving over-limit alt text, keeps the draft, and sends the saved value on reorder", async () => {
    setServer(["a", "b", "c"]);
    renderHarness();
    const slide = await screen.findByLabelText("Alt text for image 3 (optional)");
    const tooLong = "x".repeat(2201);
    fireEvent.change(slide, { target: { value: tooLong } });

    expect(screen.getByText("2201 / 2200 (over the limit)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save post and image text" })).toBeDisabled();
    fireEvent.blur(slide);
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Remove image 1 from the post" }));
    await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo b", "Photo c"]));
    // The order change persisted the saved (empty) caption, not the over-limit draft.
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [{ media_item_id: "b" }, { media_item_id: "c" }],
      caption: "Post caption",
    });
    // The edited draft survives the server update for the image still in the post.
    expect(screen.getByLabelText("Alt text for image 2 (optional)")).toHaveValue(tooLong);
  });

  it("never sends a draft or saved image text over the API per-image limit on reorder", async () => {
    const limits = { min_items: 2, max_items: 20, slide_caption_max_chars: 1000 };
    const legacy = "y".repeat(1200); // saved before the 1,000 limit existed
    serverSlideCaptions = [null, legacy];
    vi.mocked(campaignsApi.getPostFormats).mockImplementation(async () => ({
      posts: [
        igState(serverRefs, {
          media_limits: limits,
          content: { caption: serverCaption, slides: serverSlideCaptions.map((caption) => ({ caption })) },
        }),
      ],
    }));
    vi.mocked(campaignMediaApi.setSelection).mockImplementation(async (_id, _platform, body) => {
      serverRefs = body.items.map((i) => i.media_item_id);
      return igState(serverRefs, { media_limits: limits });
    });
    renderHarness();
    const first = await screen.findByLabelText("Alt text for image 1 (optional)");
    fireEvent.change(first, { target: { value: "x".repeat(1001) } });
    expect(screen.getByText("1001 / 1000 (over the limit)")).toBeInTheDocument();
    expect(screen.getByText("1200 / 1000 (over the limit)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Move image 1 down" }));
    await waitFor(() => expect(campaignMediaApi.setSelection).toHaveBeenCalled());
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [{ media_item_id: "b" }, { media_item_id: "a" }],
      caption: "Post caption",
    });
  });

  it("uses the API per-image limit and explains that image text is published as alt text", async () => {
    const hint =
      "Instagram does not show a caption on each image. The text you add to an image is published as its alt text, the description screen readers announce.";
    vi.mocked(campaignsApi.getPostFormats).mockImplementation(async () => ({
      posts: [
        igState(serverRefs, {
          publish_ready: true,
          media_limits: { min_items: 2, max_items: 20, slide_caption_max_chars: 1000, slide_caption_hint: hint },
        }),
      ],
    }));
    renderHarness();
    const slide = await screen.findByLabelText("Alt text for image 1 (optional)");
    expect(screen.getByTestId("media-slide-hint")).toHaveTextContent(hint);
    expect(slide.getAttribute("aria-describedby")).toContain("slide-hint");
    expect(screen.queryByText(/publishing is not available yet/)).not.toBeInTheDocument();

    fireEvent.change(slide, { target: { value: "x".repeat(950) } });
    expect(screen.getByText("950 / 1000")).toHaveClass("text-danger");
    fireEvent.change(slide, { target: { value: "x".repeat(1000) } });
    expect(screen.getByText("1000 / 1000")).toBeInTheDocument();
    expect(slide).not.toHaveAttribute("aria-invalid");

    fireEvent.change(slide, { target: { value: "x".repeat(1001) } });
    expect(screen.getByText("1001 / 1000 (over the limit)")).toBeInTheDocument();
    expect(slide).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Save post and image text" })).toBeDisabled();
  });

  it("moves focus to the next image's Remove button after removing, then to the heading", async () => {
    renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Remove image 1 from the post" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Remove image 1 from the post" }),
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove image 1 from the post" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Images in this post" })),
    );
  });

  it("deletes a pool image after confirmation and refreshes the post", async () => {
    vi.mocked(campaignMediaApi.remove).mockResolvedValue(undefined);
    renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Delete Photo c from the campaign" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/removes the image from the campaign/)).toBeInTheDocument();
    const callsBefore = vi.mocked(campaignsApi.getPostFormats).mock.calls.length;
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete image" }));

    await waitFor(() => expect(campaignMediaApi.remove).toHaveBeenCalledWith("camp-1", "c"));
    await waitFor(() =>
      expect(vi.mocked(campaignsApi.getPostFormats).mock.calls.length).toBeGreaterThan(callsBefore),
    );
  });

  it("returns focus to the image's Delete button when the dialog is closed with Esc (Kit 4.4)", async () => {
    renderHarness();
    const trigger = await screen.findByRole("button", { name: "Delete Photo c from the campaign" });
    trigger.focus();
    fireEvent.click(trigger);
    await screen.findByRole("dialog");
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(trigger).toHaveFocus();
  });

  it("shows a 409 pool delete error as a toast", async () => {
    const { APIError } = await import("@/lib/api");
    vi.mocked(campaignMediaApi.remove).mockRejectedValue(
      new APIError("This image is part of a published post and cannot be removed.", "MEDIA_ITEM_PUBLISHED", 409),
    );
    renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Delete Photo a from the campaign" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete image" }));
    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith(
        "This image is part of a published post and cannot be removed.",
        "error",
      ),
    );
  });

  it("disables pool Delete while a selection save is in flight", async () => {
    let resolveSave: (v: CampaignPostFormatState) => void = () => {};
    vi.mocked(campaignMediaApi.setSelection).mockImplementationOnce(
      () => new Promise((resolve) => (resolveSave = resolve)),
    );
    renderHarness();
    fireEvent.click(await screen.findByRole("button", { name: "Move image 1 down" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Delete Photo c from the campaign" })).toBeDisabled(),
    );
    resolveSave(igState(["b", "a"]));
  });

  it("rejects oversized or unsupported files before uploading", async () => {
    const user = userEvent.setup({ applyAccept: false });
    const { container } = renderHarness();
    await screen.findByText("Upload images");
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const big = new File(["x"], "big.png", { type: "image/png" });
    Object.defineProperty(big, "size", { value: 6 * 1024 * 1024 });
    const gif = new File(["gif"], "anim.gif", { type: "image/gif" });
    await user.upload(input, [big, gif]);

    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith("big.png: Image must be under 5 MB.", "error"),
    );
    expect(mockAddToast).toHaveBeenCalledWith(
      "anim.gif: Only .png, .jpg, .jpeg, and .webp files are supported.",
      "error",
    );
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
  });

  it("labels the read-only post text without a label element", async () => {
    renderHarness(<Harness readOnly />);
    const heading = await screen.findByRole("heading", { name: "Post text" });
    expect(heading.tagName).toBe("H5");
    expect(screen.getByText("Post caption")).toHaveAttribute("aria-labelledby", heading.id);
  });

  it("calls Instagram Carousel image text alt text and says when an image has none (read-only)", async () => {
    renderHarness(<Harness readOnly />);
    const empty = await screen.findAllByText("No alt text for this image.");
    expect(empty.length).toBeGreaterThan(0);
    expect(screen.queryByText("No note for this image.")).toBeNull();
  });

  it("calls X Multi-image image text a note, since X never receives it", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [igState(["a", "b"], { platform: "x", post_format: "multi_image", available_formats: ["feed", "multi_image"] })],
    });
    renderHarness(<Harness platform="x" />);
    expect(await screen.findByLabelText("Note for image 1 (optional)")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Alt text for image/)).toBeNull();
  });

  describe("Instagram Story (Story 28.6)", () => {
    const STORY_NOTE =
      "Instagram Stories do not show a caption or text on the image. The Story publishes the image only.";

    function storyState(caption = "", slideCaption: string | null = null): CampaignPostFormatState {
      return igState(["a"], {
        post_format: "story",
        available_formats: ["feed", "carousel", "story"],
        content: { caption, slides: [{ caption: slideCaption }] },
        media_limits: { min_items: 1, max_items: 1, text_supported: false, text_note: STORY_NOTE },
      });
    }

    it("shows the note instead of text fields and states the exact count", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [storyState()] });
      renderHarness();
      await waitFor(() => expect(orderedImageAlts()).toEqual(["Photo a"]));
      expect(screen.getByTestId("media-text-note")).toHaveTextContent(STORY_NOTE);
      expect(screen.getByTestId("media-count")).toHaveTextContent(
        "1 image selected. Instagram Story takes exactly 1 image. Maximum reached.",
      );
      expect(screen.queryByLabelText("Post text")).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Note for image 1/)).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Save / })).not.toBeInTheDocument();
      // Copy rules: no em-dash, double-dash, or exclamation marker.
      expect(screen.getByTestId("media-text-note").textContent).not.toMatch(/—|--|!/);
    });

    it("keeps leftover text visible so it can be cleared, never dropped silently", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
        posts: [storyState("Old caption", "Old alt")],
      });
      const user = userEvent.setup();
      renderHarness();
      const caption = await screen.findByLabelText("Post text");
      expect(caption).toHaveValue("Old caption");
      expect(caption.getAttribute("aria-describedby")).toContain("-text-note");
      expect(screen.getByLabelText(/Note for image 1/)).toHaveValue("Old alt");

      await user.clear(caption);
      await user.clear(screen.getByLabelText(/Note for image 1/));
      await user.click(screen.getByRole("button", { name: "Save post and image text" }));
      await waitFor(() => expect(campaignMediaApi.setSelection).toHaveBeenCalled());
      const body = vi.mocked(campaignMediaApi.setSelection).mock.calls.at(-1)![2];
      expect(body.caption).toBe("");
      expect(body.items).toEqual([{ media_item_id: "a" }]);
    });

    it("shows only the note in read-only mode", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [storyState()] });
      renderHarness(<Harness readOnly />);
      expect(await screen.findByTestId("media-text-note")).toHaveTextContent(STORY_NOTE);
      expect(screen.queryByText("No post text.")).not.toBeInTheDocument();
      expect(screen.queryByText("No note for this image.")).not.toBeInTheDocument();
    });
  });
});


// Story 29.10: the Threads Carousel mixes the Campaign's images and ready videos.
describe("MediaItemsManager, Threads Carousel (images and videos)", () => {
  let refs: string[];

  function threadsState(): CampaignPostFormatState {
    return {
      platform: "threads",
      post_format: "carousel",
      available_formats: ["feed", "carousel", "video"],
      locked: false,
      status: "pending",
      content: { caption: "Post text", slides: refs.map(() => ({ caption: null })) },
      validation: { valid: true, messages: [] },
      media_refs: refs,
      media_limits: {
        min_items: 2,
        max_items: 20,
        slide_caption_hint: "Threads does not show a caption on each item.",
      },
      publish_ready: true,
    } as CampaignPostFormatState;
  }

  function video(id: string, status: "ready" | "pending", fits = true) {
    return {
      id,
      status,
      url: `https://store.example/${id}.mp4`,
      filename: `${id}.mp4`,
      created_at: "2026-11-30T00:00:00",
      expires_at: null,
      metadata: status === "ready"
        ? { duration_seconds: 75, width: 1080, height: 1920, rotation: 0, container: "mp4",
            video_codec: "h264", audio_codec: "aac", frame_rate: 30, byte_size: 2_000_000, has_audio: true }
        : null,
      fits: [{ platform: "threads", post_format: "carousel", label: "Threads carousel", fits,
               messages: fits ? [] : ["This video is 6 minutes long."], blocker: null }],
    };
  }

  function ThreadsHarness({ readOnly = false }: { readOnly?: boolean }) {
    const { data } = useCampaignPostFormats("camp-1");
    const state = data?.posts.find((p) => p.platform === "threads");
    if (!state) return <p>loading</p>;
    return (
      <MediaItemsManager
        campaignId="camp-1"
        platform="threads"
        platformLabel="Threads"
        formatState={state}
        readOnly={readOnly}
      />
    );
  }

  beforeEach(() => {
    vi.clearAllMocks();
    refs = ["a", "v1"];
    vi.mocked(campaignsApi.getPostFormats).mockImplementation(async () => ({ posts: [threadsState()] }));
    vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: pool("a", "b") });
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [video("v1", "ready"), video("v2", "ready", false), video("v3", "pending")],
      upload_limits: {} as never,
      formats: [],
    } as never);
    vi.mocked(campaignMediaApi.setSelection).mockImplementation(async (_id, _platform, body) => {
      refs = body.items.map((i) => i.media_item_id);
      return threadsState();
    });
  });

  it("shows a video item with its name, length and fit, counted as items", async () => {
    renderHarness(<ThreadsHarness />);
    const list = await screen.findByRole("list", { name: "Ordered items for Threads" });
    await waitFor(() => expect(within(list).getByText("v1.mp4")).toBeInTheDocument());
    expect(within(list).getByText(/1 minute/)).toBeInTheDocument();
    expect(within(list).getByText("Fits this Carousel.")).toBeInTheDocument();
    expect(screen.getByTestId("media-count")).toHaveTextContent(
      "2 items selected. Threads Carousel takes 2 to 20 images or videos.",
    );
    expect(screen.getByRole("button", { name: "Move item 2 up" })).toBeInTheDocument();
  });

  it("says a mixed-media item with no text has no note (read-only)", async () => {
    renderHarness(<ThreadsHarness readOnly />);
    const empty = await screen.findAllByText("No note for this item.");
    expect(empty.length).toBeGreaterThan(0);
  });

  it("lists only ready videos and adds one to the end of the order", async () => {
    const user = userEvent.setup();
    renderHarness(<ThreadsHarness />);
    const videos = await screen.findByRole("list", { name: "Campaign videos" });
    await waitFor(() => expect(within(videos).getByText("v2.mp4")).toBeInTheDocument());
    expect(within(videos).queryByText("v3.mp4")).toBeNull();
    expect(within(videos).getByText("Does not fit this Carousel.")).toBeInTheDocument();
    await user.click(within(videos).getByRole("button", { name: "Add v2.mp4 to the post" }));
    await waitFor(() =>
      expect(campaignMediaApi.setSelection).toHaveBeenCalledWith(
        "camp-1",
        "threads",
        expect.objectContaining({ items: [{ media_item_id: "a" }, { media_item_id: "v1" }, { media_item_id: "v2" }] }),
      ),
    );
  });

  it("says the videos are loading or could not load, never that a video item is unavailable", async () => {
    vi.mocked(campaignVideosApi.list).mockRejectedValue(new Error("down"));
    renderHarness(<ThreadsHarness />);
    expect(await screen.findByText("Campaign videos could not load.")).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Ordered items for Threads" });
    expect(within(list).getByText("Videos could not load")).toBeInTheDocument();
    expect(within(list).queryByText("Item unavailable")).toBeNull();
  });

  it("an Instagram Carousel never loads or lists videos", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockImplementation(async () => ({ posts: [igState(["a", "b"])] }));
    renderHarness();
    await screen.findByRole("list", { name: "Ordered images for Instagram" });
    expect(screen.queryByTestId("media-video-pool")).toBeNull();
    expect(campaignVideosApi.list).not.toHaveBeenCalled();
  });
});
