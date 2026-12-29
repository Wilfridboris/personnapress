import { describe, it, expect, vi, beforeEach } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { DestinationCardBody } from "@/components/campaigns/DestinationCardBody";
import { DestinationCardMedia, PostMediaSavedContext } from "@/components/campaigns/DestinationCardMedia";
import { FRAMES_UNPLAYABLE, FRAMES_UNREACHABLE, FRAMES_WAIT_MS } from "@/components/campaigns/VideoCoverDialog";
import { APIError, campaignMediaApi, campaignsApi, campaignVideosApi } from "@/lib/api";
import { useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { useUIStore } from "@/lib/stores/useUIStore";
import {
  COVER_REMOVED,
  COVER_UNREADABLE,
  CoverError,
  OTHER_POSTS_CHANGED,
  POSTS_NOT_READ,
  POST_OTHER_FORMAT,
  POST_OTHER_VIDEO,
  frameToCover,
  imageToCover,
} from "@/lib/videoCover";
import type { CampaignPostFormatState, VideoAsset } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  campaignsApi: { getPostFormats: vi.fn(), patchImage: vi.fn() },
  campaignMediaApi: { list: vi.fn(), upload: vi.fn(), setSelection: vi.fn(), patchAlt: vi.fn(), remove: vi.fn() },
  campaignVideosApi: { list: vi.fn(), startUpload: vi.fn(), confirm: vi.fn(), remove: vi.fn() },
  APIError: class APIError extends Error {
    status: number;
    code: string;
    constructor(message: string, code = "ERR", status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  },
}));

// The canvas work has its own tests (videoCover.test.ts); jsdom has no decoder.
vi.mock("@/lib/videoCover", async (orig) => ({
  ...(await orig<typeof import("@/lib/videoCover")>()),
  frameToCover: vi.fn(),
  imageToCover: vi.fn(),
}));

const jpeg = () => new Blob(["jpeg"], { type: "image/jpeg" });

function video(id: string, width = 1080, height = 1920): VideoAsset {
  return {
    id,
    status: "ready",
    url: `https://cdn.test/${id}.mp4`,
    filename: `${id}.mp4`,
    created_at: "",
    expires_at: null,
    metadata: { duration_seconds: 24, width, height, rotation: 0 } as VideoAsset["metadata"],
    fits: [],
  };
}

function image(id: string, alt: string | null = null) {
  return { id, url: `https://cdn.test/${id}.jpg`, alt, media_type: "image" as const, position: 0, created_at: "" };
}

function leg(
  platform: string,
  post_format: CampaignPostFormatState["post_format"],
  extra: Partial<CampaignPostFormatState> = {},
): CampaignPostFormatState {
  return {
    platform,
    post_format,
    available_formats: [post_format],
    locked: false,
    status: "pending",
    media_refs: ["v1"],
    media_limits: { min_items: 1, max_items: 1 },
    content: { caption: "Post", share_to_feed: true },
    cover_media_id: null,
    cover_offset_ms: null,
    trial: null,
    takes_cover: ["instagram:reel", "x:video", "linkedin:video"].includes(`${platform}:${post_format}`),
    cover_left_out: false,
    ...extra,
  };
}

/** A small server: it keeps the posts and the images, as the API does. */
let posts: CampaignPostFormatState[];
let images: { id: string; url: string; alt: string | null; media_type: "image"; position: number; created_at: string }[];
const onMediaSaved = vi.fn();
const NAMES: Record<string, string> = { instagram: "Instagram", x: "X", linkedin: "LinkedIn", facebook_page: "Facebook", threads: "Threads" };

function Card({ platform }: { platform: string }) {
  const { data } = useCampaignPostFormats("camp-1");
  const state = data?.posts.find((p) => p.platform === platform);
  return state ? (
    <DestinationCardMedia campaignId="camp-1" platformName={NAMES[platform]} state={state} slides={{}} onSlideChange={vi.fn()} />
  ) : null;
}

function renderCard(platform = "instagram", strict = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const ui = (
    <QueryClientProvider client={client}>
      <PostMediaSavedContext.Provider value={onMediaSaved}>
        <Card platform={platform} />
      </PostMediaSavedContext.Provider>
    </QueryClientProvider>
  );
  return { ...render(strict ? <StrictMode>{ui}</StrictMode> : ui), client };
}

/** Makes the dialog's video element behave like one that loaded. */
function playable(el: HTMLVideoElement, width = 1080, height = 1920, more: { readyState?: number; duration?: number } = {}) {
  Object.defineProperties(el, {
    readyState: { value: more.readyState ?? 4, configurable: true },
    videoWidth: { value: width, configurable: true },
    videoHeight: { value: height, configurable: true },
    duration: { value: more.duration ?? 24, configurable: true },
    seeking: { value: false, configurable: true },
    currentTime: { value: 0, writable: true, configurable: true },
  });
  fireEvent.loadedMetadata(el);
}

async function openCover(name = "Choose cover") {
  fireEvent.click(await screen.findByRole("button", { name }));
  const dialog = await screen.findByRole("dialog");
  return { dialog, player: dialog.querySelector("video") as HTMLVideoElement };
}

const pick = (dialog: HTMLElement, name = "own.png", type = "image/png") =>
  fireEvent.change(within(dialog).getByTestId("cover-image-input"), { target: { files: [new File(["x"], name, { type })] } });
const saveCover = (dialog: HTMLElement) => fireEvent.click(within(dialog).getByRole("button", { name: "Save cover" }));
const puts = () => vi.mocked(campaignMediaApi.setSelection).mock.calls.map(([, platform, body]) => ({ platform, ...body }));

beforeEach(() => {
  vi.clearAllMocks();
  posts = [leg("instagram", "reel")];
  images = [];
  URL.createObjectURL = vi.fn(() => "blob:own");
  URL.revokeObjectURL = vi.fn();
  useUIStore.setState({ toasts: [] });
  HTMLMediaElement.prototype.play = vi.fn(async () => undefined);
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true })));
  vi.mocked(campaignMediaApi.remove).mockImplementation(async (_id, item) => {
    images = images.filter((i) => i.id !== item);
  });
  vi.mocked(frameToCover).mockImplementation(async () => jpeg());
  vi.mocked(imageToCover).mockImplementation(async () => jpeg());
  vi.mocked(campaignsApi.getPostFormats).mockImplementation(async () => ({ posts: [...posts] }) as never);
  vi.mocked(campaignMediaApi.list).mockImplementation(async () => ({ items: [...images] }) as never);
  vi.mocked(campaignVideosApi.list).mockResolvedValue({
    items: [video("v1"), video("v2", 1920, 1080)],
    formats: [],
    upload_limits: { max_bytes: 1, containers: [], container_summary: "", mime_types: ["video/mp4"], extensions: [".mp4"], max_items: 5 },
  } as never);
  vi.mocked(campaignMediaApi.upload).mockImplementation(async (_id, _file, alt) => {
    const id = `up${images.length + 1}`;
    const item = { id, url: `https://cdn.test/${id}.jpg`, alt: alt ?? null, media_type: "image" as const, position: images.length, created_at: "" };
    images = [...images, item];
    return item as never;
  });
  vi.mocked(campaignMediaApi.setSelection).mockImplementation(async (_id, platform, body) => {
    const { items, share_to_feed, ...choices } = body as Record<string, unknown> & { items: { media_item_id: string }[] };
    void share_to_feed;
    const before = posts.find((p) => p.platform === platform) as CampaignPostFormatState;
    const refs = items.map((i) => i.media_item_id);
    // Another video clears the cover, as the API does.
    const cleared = refs[0] !== before.media_refs?.[0] ? { cover_media_id: null, cover_offset_ms: null } : {};
    const next = { ...before, media_refs: refs, ...cleared, ...choices } as CampaignPostFormatState;
    if ("cover_media_id" in choices && !("cover_offset_ms" in choices)) next.cover_offset_ms = null;
    posts = posts.map((p) => (p.platform === platform ? next : p));
    return { ...next, campaign_status: "pending_approval" } as never;
  });
});

describe("the cover of a video post (Story 36-8b)", () => {
  it("saves the frame the slider shows, and the post keeps it after a reload", async () => {
    const first = renderCard();
    expect(await screen.findByText("Instagram picks the cover.")).toBeInTheDocument();
    const { dialog, player } = await openCover();
    expect(dialog).toHaveAccessibleName("Cover for Instagram Reel");
    const slider = within(dialog).getByRole("slider", { name: "Choose a frame" });
    expect(slider).toBeDisabled();
    // The frames are read back from the element, so it asks for the file with permission.
    expect(player.crossOrigin).toBe("anonymous");
    playable(player);
    expect(slider).toBeEnabled();
    expect(slider).toHaveAttribute("max", "23900");

    fireEvent.change(slider, { target: { value: "4200" } });
    expect(player.currentTime).toBe(4.2);
    expect(slider).toHaveAttribute("aria-valuetext", "0:04.2 of 0:24.0");
    fireEvent.click(within(dialog).getByRole("button", { name: "A little later" }));
    expect(player.currentTime).toBe(4.3);
    fireEvent.click(within(dialog).getByRole("button", { name: "A little earlier" }));

    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(frameToCover).toHaveBeenCalledWith(player);
    const [, file, alt] = vi.mocked(campaignMediaApi.upload).mock.calls[0];
    expect(file.type).toBe("image/jpeg");
    expect(alt).toBe("Frame at 0:04.2 of v1.mp4");
    // Only what changed goes to the server, so the text and the Feed choice stay.
    expect(puts()).toEqual([
      { platform: "instagram", items: [{ media_item_id: "v1" }], cover_media_id: "up1", cover_offset_ms: 4200 },
    ]);
    expect(await screen.findByText("Frame at 0:04.2")).toBeInTheDocument();
    expect(screen.getByText("Cover saved.")).toBeInTheDocument();
    // An approved Campaign goes back to review; the page is told.
    expect(onMediaSaved).toHaveBeenCalledWith("instagram", "pending_approval", undefined);

    first.unmount();
    renderCard();
    expect(await screen.findByText("Frame at 0:04.2")).toBeInTheDocument();
    await waitFor(() => expect(document.querySelector("[data-cover-image]")).toHaveAttribute("src", "https://cdn.test/up1.jpg"));
    const again = await openCover("Change cover");
    playable(again.player);
    expect(within(again.dialog).getByRole("slider")).toHaveValue("4200");
    expect(again.player.currentTime).toBe(4.2);
  });

  it("sends the video only to the last moment asked for while it is still seeking", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    const slider = within(dialog).getByRole("slider");
    fireEvent.change(slider, { target: { value: "1000" } });
    Object.defineProperty(player, "seeking", { value: true, configurable: true });
    fireEvent.change(slider, { target: { value: "2000" } });
    fireEvent.change(slider, { target: { value: "3000" } });
    expect(player.currentTime).toBe(1);
    Object.defineProperty(player, "seeking", { value: false, configurable: true });
    fireEvent.seeked(player);
    expect(player.currentTime).toBe(3);
  });

  it("shows the server's message when the upload fails, keeps the choice, and saves on the next try", async () => {
    vi.mocked(campaignMediaApi.upload).mockRejectedValueOnce(new APIError("The image could not be stored.", "X", 503));
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "7000" } });
    saveCover(dialog);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("The image could not be stored.");
    expect(within(dialog).getByRole("slider")).toHaveValue("7000");
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByText("Frame at 0:07.0")).toBeInTheDocument();
  });

  it("does not upload the image again when only the post refused it", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(new APIError("This post is publishing.", "X", 409));
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    saveCover(dialog);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("This post is publishing.");
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1);
  });

  it("uses an image of the customer's own, without a moment", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "old", cover_offset_ms: 4200 })];
    images = [image("old", "Frame at 0:04.2 of v1.mp4")];
    renderCard();
    const { dialog, player } = await openCover("Change cover");
    playable(player);
    pick(dialog);
    expect(await within(dialog).findByRole("img", { name: "Your image: own.png" })).toHaveAttribute("src", "blob:own");
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(vi.mocked(campaignMediaApi.upload).mock.calls[0][2]).toBe("Cover for v1.mp4");
    expect(puts()).toEqual([{ platform: "instagram", items: [{ media_item_id: "v1" }], cover_media_id: "up2" }]);
    expect(await screen.findByText("Your image")).toBeInTheDocument();
    // The image the post had before is the customer's: it stays in Media.
    expect(campaignMediaApi.remove).not.toHaveBeenCalled();
  });

  it("says plainly that an image cannot be read and keeps the frame", async () => {
    vi.mocked(imageToCover).mockRejectedValueOnce(new CoverError(COVER_UNREADABLE));
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    pick(dialog, "broken.png");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("broken.png could not be read. Choose another image.");
    expect(within(dialog).getByRole("slider")).toBeInTheDocument();
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
  });

  it("warns when the video or image has another shape than the post", async () => {
    posts = [leg("instagram", "reel", { media_refs: ["v2"] })];
    renderCard();
    const { dialog, player } = await openCover();
    playable(player, 1920, 1080);
    expect(within(dialog).getByText("This video is not the same shape as the post. Instagram may cut it to what you see here.")).toBeInTheDocument();
  });

  it.each([
    ["has no decoder for it", 4, FRAMES_UNPLAYABLE],
    ["could not fetch it", 2, FRAMES_UNREACHABLE],
  ])("offers only an own image, with the reason, when the browser %s", async (_why, code, reason) => {
    renderCard();
    const { dialog, player } = await openCover();
    Object.defineProperty(player, "error", { value: { code } });
    fireEvent.error(player);
    expect(await within(dialog).findByText(reason)).toBeInTheDocument();
    expect(within(dialog).queryByRole("slider")).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Save cover" })).toHaveAccessibleDescription("Choose an image first.");
    pick(dialog);
    await within(dialog).findByRole("img", { name: "Your image: own.png" });
    expect(within(dialog).queryByRole("button", { name: "Use a frame instead" })).toBeNull();
    saveCover(dialog);
    await waitFor(() => expect(puts()).toHaveLength(1));
  });

  it("treats a video with sound but no picture as one it cannot play", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    playable(player, 0, 0);
    expect(within(dialog).getByText(FRAMES_UNPLAYABLE)).toBeInTheDocument();
  });

  it("removes the cover and leaves focus on Choose cover", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "up1", cover_offset_ms: 4200 })];
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "Remove cover" }));
    expect(await screen.findByText("Instagram picks the cover.")).toBeInTheDocument();
    expect(puts()).toEqual([{ platform: "instagram", items: [{ media_item_id: "v1" }], cover_media_id: null }]);
    expect(screen.getByRole("button", { name: "Choose cover" })).toHaveFocus();
  });

  it("puts the cover on every video post that takes one, and says which", async () => {
    posts = [
      leg("instagram", "reel"),
      leg("x", "video"),
      leg("linkedin", "video", { media_refs: ["v2"] }),
      leg("facebook_page", "reel"),
      leg("threads", "video"),
    ];
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    const all = within(dialog).getByRole("checkbox", { name: "Use this cover for all video posts in this Campaign" });
    expect(all).not.toBeChecked();
    expect(all).toHaveAccessibleDescription(
      "Also goes on X Video and LinkedIn Video. LinkedIn Video shows a different video. Facebook Reel and Threads Video do not take a cover.",
    );
    fireEvent.click(all);
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "4200" } });
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(useUIStore.getState().toasts).toMatchObject([
      { type: "success", message: "Cover saved on Instagram Reel, X Video and LinkedIn Video." },
    ]);
    // Told once, with how many posts changed, for the review notice.
    expect(onMediaSaved.mock.calls).toEqual([["instagram", "pending_approval", 3]]);
    expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1);
    expect(puts().map((p) => p.platform)).toEqual(["instagram", "x", "linkedin"]);
    expect(puts()[1]).toMatchObject({ cover_media_id: "up1", cover_offset_ms: 4200 });
    // The moment belongs to the other video, so LinkedIn gets the image alone.
    expect(puts()[2]).not.toHaveProperty("cover_offset_ms");
  });

  it("leaves out a post whose video was deleted (Story 36-9)", async () => {
    posts = [leg("instagram", "reel"), leg("x", "video"), leg("linkedin", "video", { media_refs: ["gone"] })];
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [video("v1"), { ...video("gone"), status: "removed", url: null }],
      formats: [],
      upload_limits: { max_bytes: 1, containers: [], container_summary: "", mime_types: ["video/mp4"], extensions: [".mp4"], max_items: 5 },
    } as never);
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    const all = within(dialog).getByRole("checkbox", { name: "Use this cover for all video posts in this Campaign" });
    expect(all).toHaveAccessibleDescription("Also goes on X Video. LinkedIn Video has no video yet, so it gets no cover.");
    fireEvent.click(all);
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts().map((p) => p.platform)).toEqual(["instagram", "x"]);
  });

  it("names the post that refused the cover and keeps the dialog open", async () => {
    posts = [leg("instagram", "reel"), leg("x", "video")];
    const server = vi.mocked(campaignMediaApi.setSelection).getMockImplementation()!;
    vi.mocked(campaignMediaApi.setSelection).mockImplementation(async (...args) => {
      if (args[1] === "x") throw new APIError("This post is publishing.", "X", 409);
      return server(...args);
    });
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.click(within(dialog).getByRole("checkbox"));
    saveCover(dialog);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Saved on Instagram Reel. Not saved on X Video.X Video: This post is publishing.",
    );
    expect(within(dialog).getByRole("button", { name: "Close" })).toBeInTheDocument();
    expect(onMediaSaved.mock.calls).toEqual([["instagram", "pending_approval", undefined]]);
  });

  it.each([
    ["facebook_page", "reel"],
    ["threads", "video"],
    ["instagram", "story"],
  ] as const)("has no cover and no Trial Reel on %s %s", async (platform, format) => {
    posts = [leg(platform, format)];
    renderCard(platform);
    await screen.findByText("v1.mp4");
    expect(document.querySelector("[data-video-cover]")).toBeNull();
    expect(screen.queryByRole("checkbox", { name: "Post as a Trial Reel" })).toBeNull();
  });

  it("asks for no cover while the post has no video", async () => {
    posts = [leg("instagram", "reel", { media_refs: [] })];
    renderCard();
    await screen.findByText("No media chosen for this Reel yet.");
    expect(document.querySelector("[data-video-cover]")).toBeNull();
  });
});

describe("Trial Reel (Story 36-8b)", () => {
  it("turns on with the customer's own choice first, and takes the Feed question away", async () => {
    renderCard();
    const box = await screen.findByRole("checkbox", { name: "Post as a Trial Reel" });
    expect(box).toHaveAccessibleDescription(
      "Shown to people who do not follow you. Your followers do not get it until it is shared with everyone.",
    );
    expect(screen.getByRole("checkbox", { name: "Also show in the feed" })).toBeInTheDocument();
    expect(screen.queryByRole("radiogroup")).toBeNull();

    fireEvent.click(box);
    const group = await screen.findByRole("radiogroup", { name: "After the trial" });
    expect(screen.queryByRole("checkbox", { name: "Also show in the feed" })).toBeNull();
    const [manual, auto] = within(group).getAllByRole("radio");
    expect(manual).toHaveAccessibleName("I share it with everyone myself, in Instagram");
    expect(manual).toBeChecked();
    expect(manual).toHaveAccessibleDescription("Until you do, your followers do not get it.");
    expect(auto).toHaveAccessibleName("Instagram shares it if it does well");
    expect(auto).toHaveAccessibleDescription("Instagram decides from its views in the first 72 hours.");
    expect(box).toHaveAccessibleDescription(/public accounts with enough followers\. .* nothing is posted and the post says why\.$/);
    // The group shows that it waits for the save.
    expect(group).toHaveAttribute("aria-disabled", "true");
    await waitFor(() => expect(onMediaSaved).toHaveBeenCalledWith("instagram", "pending_approval"));
    expect(puts()).toEqual([{ platform: "instagram", items: [{ media_item_id: "v1" }], trial: "manual" }]);

    await waitFor(() => expect(box).not.toHaveAttribute("aria-disabled"));
    fireEvent.click(auto);
    await waitFor(() => expect(puts()[1]).toMatchObject({ trial: "auto" }));
    await waitFor(() => expect(box).not.toHaveAttribute("aria-disabled"));
    fireEvent.click(box);
    await waitFor(() => expect(puts()[2]).toMatchObject({ trial: null }));
    expect(await screen.findByRole("checkbox", { name: "Also show in the feed" })).toBeInTheDocument();
  });

  it("goes back and shows the server's message when the save fails", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(new APIError("This post is publishing.", "X", 409));
    renderCard();
    const box = await screen.findByRole("checkbox", { name: "Post as a Trial Reel" });
    await act(async () => {
      fireEvent.click(box);
    });
    expect(await screen.findByText("This post is publishing.")).toBeInTheDocument();
    expect(box).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Also show in the feed" })).toBeInTheDocument();
  });

  it("is not on X or LinkedIn", async () => {
    posts = [leg("x", "video")];
    renderCard("x");
    expect(await screen.findByText("X picks the cover.")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "Post as a Trial Reel" })).toBeNull();
  });
});

/** Each platform named refuses its next save, once. */
function refuse(...platforms: string[]) {
  const server = vi.mocked(campaignMediaApi.setSelection).getMockImplementation()!;
  const left = new Set(platforms);
  vi.mocked(campaignMediaApi.setSelection).mockImplementation(async (...args) => {
    if (left.delete(args[1])) throw new APIError("This post is publishing.", "X", 409);
    return server(...args);
  });
}
const allPosts = (dialog: HTMLElement) => within(dialog).getByRole("checkbox");
const tick = () => act(async () => new Promise((r) => setTimeout(r, 20)));

describe("saving a cover on several posts", () => {
  it("keeps each other post's own video", async () => {
    posts = [leg("instagram", "reel"), leg("linkedin", "video", { media_refs: ["v2"] })];
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.click(allPosts(dialog));
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts()).toEqual([
      { platform: "instagram", items: [{ media_item_id: "v1" }], cover_media_id: "up1", cover_offset_ms: 0 },
      { platform: "linkedin", items: [{ media_item_id: "v2" }], cover_media_id: "up1" },
    ]);
  });

  it("goes on after one post refuses, and Try again does only what is left", async () => {
    posts = [leg("instagram", "reel"), leg("x", "video"), leg("linkedin", "video")];
    refuse("x");
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.click(allPosts(dialog));
    saveCover(dialog);
    const alert = await within(dialog).findByRole("alert");
    const lines = [...alert.querySelectorAll("p")].map((p) => p.textContent);
    expect(lines).toEqual([
      "Saved on Instagram Reel and LinkedIn Video. Not saved on X Video.",
      "X Video: This post is publishing.",
    ]);
    expect(onMediaSaved.mock.calls).toEqual([["instagram", "pending_approval", 2]]);
    vi.mocked(campaignMediaApi.setSelection).mockClear();
    fireEvent.click(within(dialog).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1);
    expect(puts()).toEqual([{ platform: "x", items: [{ media_item_id: "v1" }], cover_media_id: "up1", cover_offset_ms: 0 }]);
    expect(useUIStore.getState().toasts[0].message).toBe("Cover saved on Instagram Reel, LinkedIn Video and X Video.");
    expect(campaignMediaApi.remove).not.toHaveBeenCalled();
  });

  it("starts over when another moment is chosen after a half save", async () => {
    posts = [leg("instagram", "reel"), leg("x", "video")];
    refuse("x");
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.click(allPosts(dialog));
    saveCover(dialog);
    await within(dialog).findByRole("alert");
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "7000" } });
    expect(within(dialog).queryByRole("alert")).toBeNull();
    vi.mocked(campaignMediaApi.setSelection).mockClear();
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts().map((p) => [p.platform, p.cover_offset_ms])).toEqual([["instagram", 7000], ["x", 7000]]);
  });

  it("puts the cover the post already has on the other posts without a new upload", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1", cover_offset_ms: 4200 }), leg("x", "video")];
    renderCard();
    const { dialog, player } = await openCover("Change cover");
    playable(player);
    fireEvent.click(allPosts(dialog));
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
    expect(puts()).toEqual([{ platform: "x", items: [{ media_item_id: "v1" }], cover_media_id: "c1", cover_offset_ms: 4200 }]);
    expect(onMediaSaved.mock.calls).toEqual([["x", "pending_approval", undefined]]);
  });

  it("names a cover it replaces and a post without a video", async () => {
    posts = [leg("instagram", "reel"), leg("x", "video", { cover_media_id: "c9" }), leg("linkedin", "video", { media_refs: [] })];
    renderCard();
    const { dialog } = await openCover();
    expect(allPosts(dialog)).toHaveAccessibleDescription(
      "Also goes on X Video. This replaces the cover X Video has now. LinkedIn Video has no video yet, so it gets no cover.",
    );
  });

  it("stops when the other posts are not what the checkbox said any more", async () => {
    posts = [leg("instagram", "reel"), leg("x", "video")];
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.click(allPosts(dialog));
    posts = [posts[0], { ...posts[1], cover_media_id: "elsewhere" }];
    saveCover(dialog);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(OTHER_POSTS_CHANGED);
    expect(puts()).toEqual([]);
    expect(allPosts(dialog)).toHaveAccessibleDescription(/This replaces the cover X Video has now\./);
    saveCover(dialog);
    await waitFor(() => expect(puts()).toHaveLength(2));
  });

  it("also warns about the shape of the other posts, once they are chosen", async () => {
    posts = [leg("instagram", "reel"), leg("linkedin", "video", { media_refs: ["v2"] })];
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    expect(dialog.querySelector("[data-cover-cropped]")).toBeNull();
    fireEvent.click(allPosts(dialog));
    expect(dialog.querySelector("[data-cover-cropped]")).toHaveTextContent(
      "This video is not the same shape as LinkedIn Video, so it may be cut there.",
    );
  });
});

describe("a tab with old data", () => {
  it("stops when the post has another video now, and saves nothing", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    posts = [leg("instagram", "reel", { media_refs: ["v2"] })];
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByRole("alert")).toHaveTextContent(POST_OTHER_VIDEO);
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
    // The next cover is for the video the post has now, and clears the message.
    const again = await openCover();
    expect(again.player).toHaveAttribute("src", "https://cdn.test/v2.mp4");
    playable(again.player, 1920, 1080);
    saveCover(again.dialog);
    await waitFor(() => expect(puts()).toMatchObject([{ items: [{ media_item_id: "v2" }], cover_media_id: "up1" }]));
    await waitFor(() => expect(screen.queryByText(POST_OTHER_VIDEO)).toBeNull());
  });

  it("does not remove a cover that belongs to another video", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1", cover_offset_ms: 4200 })];
    renderCard();
    const remove = await screen.findByRole("button", { name: "Remove cover" });
    posts = [leg("instagram", "reel", { media_refs: ["v2"], cover_media_id: "c2" })];
    fireEvent.click(remove);
    expect(await screen.findByText(POST_OTHER_VIDEO)).toBeInTheDocument();
    expect(puts()).toEqual([]);
  });

  it("turns the trial on without putting the earlier video back", async () => {
    renderCard();
    const box = await screen.findByRole("checkbox", { name: "Post as a Trial Reel" });
    posts = [leg("instagram", "reel", { media_refs: ["v2"], cover_media_id: "c2" })];
    fireEvent.click(box);
    await waitFor(() => expect(puts()).toEqual([{ platform: "instagram", items: [{ media_item_id: "v2" }], trial: "manual" }]));
    expect(posts[0].cover_media_id).toBe("c2");
  });

  it("saves nothing on a post with another format, or when the posts cannot be read", async () => {
    renderCard();
    const box = await screen.findByRole("checkbox", { name: "Post as a Trial Reel" });
    vi.mocked(campaignsApi.getPostFormats).mockRejectedValueOnce(new Error("offline"));
    fireEvent.click(box);
    expect(await screen.findByText(POSTS_NOT_READ)).toBeInTheDocument();
    posts = [leg("instagram", "story")];
    fireEvent.click(box);
    expect(await screen.findByText(POST_OTHER_FORMAT)).toBeInTheDocument();
    expect(puts()).toEqual([]);
  });
});

describe("the choices in the cover dialog", () => {
  const saved = () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1", cover_offset_ms: 4200 })];
    images = [image("c1", "Frame at 0:04.2 of v1.mp4")];
  };

  it("shows the saved cover itself until the slider moves", async () => {
    saved();
    renderCard();
    await waitFor(() => expect(document.querySelector("[data-cover-image]")).not.toBeNull());
    const { dialog, player } = await openCover("Change cover");
    playable(player);
    expect(within(dialog).getByRole("img", { name: "The cover now" })).toHaveAttribute("src", "https://cdn.test/c1.jpg");
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "5000" } });
    expect(within(dialog).queryByRole("img")).toBeNull();
  });

  it("saves nothing when the cover did not change", async () => {
    saved();
    renderCard();
    const { dialog, player } = await openCover("Change cover");
    playable(player);
    expect(within(dialog).queryByRole("checkbox")).toBeNull();
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.upload).not.toHaveBeenCalled();
    expect(puts()).toEqual([]);
  });

  it("keeps the frame and the image while switching, with focus on the new choice", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "7000" } });
    pick(dialog);
    await within(dialog).findByRole("img", { name: "Your image: own.png" });
    expect(dialog.querySelector("[data-chosen-image]")).toHaveTextContent("own.png");
    expect(dialog.querySelector("[data-chosen-image]")).toHaveAttribute("role", "status");
    player.currentTime = 0;
    fireEvent.click(within(dialog).getByRole("button", { name: "Use a frame instead" }));
    const slider = within(dialog).getByRole("slider");
    expect(slider).toHaveValue("7000");
    expect(slider).toHaveFocus();
    // Hidden until now, so the video is sent to its moment again.
    expect(player.currentTime).toBe(7);
    expect(dialog.querySelector("[data-chosen-image]")).toBeEmptyDOMElement();
    fireEvent.click(within(dialog).getByRole("button", { name: "Back to your image" }));
    expect(within(dialog).getByRole("img", { name: "Your image: own.png" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Use another image" })).toHaveFocus();
    expect(imageToCover).toHaveBeenCalledTimes(1);
  });

  it("puts focus on the image button while the frames are not there yet", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1" })];
    images = [image("c1", "Cover for v1.mp4")];
    renderCard();
    await waitFor(() => expect(document.querySelector("[data-cover-image]")).not.toBeNull());
    const { dialog } = await openCover("Change cover");
    fireEvent.click(within(dialog).getByRole("button", { name: "Use a frame instead" }));
    expect(within(dialog).getByRole("slider")).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Use another image" })).toHaveFocus();
    expect(within(dialog).getByRole("button", { name: "Back to your image" })).toBeInTheDocument();
  });

  it("says the cover has not changed when a new image cannot be read", async () => {
    saved();
    vi.mocked(imageToCover).mockRejectedValueOnce(new CoverError(COVER_UNREADABLE));
    renderCard();
    const { dialog } = await openCover("Change cover");
    pick(dialog, "holiday.png");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "holiday.png could not be read. Your cover has not changed. Choose another image.",
    );
  });

  it("warns when an own image has another shape, and not when it fits", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    expect(dialog.querySelector("[data-cover-cropped]")).toBeNull();
    pick(dialog);
    const img = await within(dialog).findByRole("img", { name: "Your image: own.png" });
    Object.defineProperties(img, { naturalWidth: { value: 1000 }, naturalHeight: { value: 1000 } });
    fireEvent.load(img);
    expect(
      within(dialog).getByText("This image is not the same shape as the post. Instagram may cut it to what you see here."),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Use a frame instead" }));
    expect(dialog.querySelector("[data-cover-cropped]")).toBeNull();
  });

  it("ignores a slow image once another was picked", async () => {
    const waits: ((b: Blob) => void)[] = [];
    vi.mocked(imageToCover).mockImplementation(() => new Promise((r) => waits.push(r)));
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    pick(dialog, "slow.png");
    pick(dialog, "fast.png");
    await act(async () => waits[1](jpeg()));
    await act(async () => waits[0](jpeg()));
    expect(within(dialog).getByRole("img", { name: "Your image: fast.png" })).toBeInTheDocument();
  });

  it("makes no address for an image read after the dialog closed", async () => {
    let done: (b: Blob) => void = () => undefined;
    vi.mocked(imageToCover).mockImplementation(() => new Promise((r) => (done = r)));
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    pick(dialog);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await act(async () => done(jpeg()));
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("keeps the address of the image while it shows and releases it after", async () => {
    let n = 0;
    URL.createObjectURL = vi.fn(() => `blob:own-${(n += 1)}`);
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    pick(dialog, "one.png");
    await within(dialog).findByRole("img", { name: "Your image: one.png" });
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    pick(dialog, "two.png");
    await within(dialog).findByRole("img", { name: "Your image: two.png" });
    await waitFor(() => expect(vi.mocked(URL.revokeObjectURL).mock.calls).toEqual([["blob:own-1"]]));
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(vi.mocked(URL.revokeObjectURL).mock.calls).toEqual([["blob:own-1"], ["blob:own-2"]]));
  });
});

describe("images the cover dialog uploads", () => {
  it("uploads again for another moment after a refusal, and removes the one no post uses", async () => {
    refuse("instagram");
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    saveCover(dialog);
    await within(dialog).findByRole("alert");
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "7000" } });
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts().at(-1)).toMatchObject({ cover_media_id: "up2", cover_offset_ms: 7000 });
    await waitFor(() => expect(vi.mocked(campaignMediaApi.remove).mock.calls).toEqual([["camp-1", "up1"]]));
  });

  it("does not upload an own image twice when the post refused it", async () => {
    refuse("instagram");
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    pick(dialog);
    await within(dialog).findByRole("img", { name: "Your image: own.png" });
    saveCover(dialog);
    await within(dialog).findByRole("alert");
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1);
  });

  it("removes its upload on Cancel, unless a post uses it by then", async () => {
    refuse("instagram");
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    saveCover(dialog);
    await within(dialog).findByRole("alert");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(vi.mocked(campaignMediaApi.remove).mock.calls).toEqual([["camp-1", "up1"]]));

    refuse("instagram");
    const again = await openCover();
    playable(again.player);
    saveCover(again.dialog);
    await within(again.dialog).findByRole("alert");
    const used = vi.mocked(campaignMediaApi.upload).mock.results.length;
    const id = ((await vi.mocked(campaignMediaApi.upload).mock.results[used - 1].value) as { id: string }).id;
    posts = [leg("instagram", "reel"), leg("linkedin", "multi_image", { media_refs: [id] })];
    fireEvent.click(within(again.dialog).getByRole("button", { name: "Cancel" }));
    await tick();
    expect(campaignMediaApi.remove).toHaveBeenCalledTimes(1);
  });

  it("makes the image again when the Campaign no longer has it", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(
      new APIError("The cover must be one of this campaign's images.", "COVER_NOT_IN_CAMPAIGN", 422),
    );
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    saveCover(dialog);
    await within(dialog).findByRole("alert");
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.upload).toHaveBeenCalledTimes(2);
  });
});

describe("the video in the cover dialog, on phones too", () => {
  it("asks for the first frame a hair after the start, and waits until there is a picture", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    expect(player).toHaveAttribute("preload", "auto");
    playable(player, 1080, 1920, { readyState: 1 });
    expect(player.currentTime).toBe(0.001);
    expect(within(dialog).getByRole("slider")).toBeDisabled();
    expect(within(dialog).getByText("Loading the video.")).toBeInTheDocument();
    fireEvent.seeked(player);
    expect(within(dialog).getByRole("slider")).toBeEnabled();
    expect(within(dialog).queryByText("Loading the video.")).toBeNull();
  });

  it("starts and stops the video inside the tap when the phone holds no picture yet", async () => {
    vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValue(new DOMException("no", "NotAllowedError"));
    renderCard();
    const { dialog, player } = await openCover();
    playable(player, 1080, 1920, { readyState: 1 });
    fireEvent.seeked(player);
    vi.mocked(HTMLMediaElement.prototype.pause).mockClear();
    saveCover(dialog);
    // In the tap itself, before anything is waited for.
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(1);
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(puts()).toHaveLength(1);
  });

  it("says the video could not load after 15 seconds, and still takes it when it comes", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    vi.useFakeTimers();
    try {
      // The clock of the dialog started before the fake one: open it again under the fake one.
      fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      await act(async () => vi.advanceTimersByTimeAsync(500));
      fireEvent.click(screen.getByRole("button", { name: "Choose cover" }));
      const again = screen.getByRole("dialog");
      await act(async () => vi.advanceTimersByTimeAsync(FRAMES_WAIT_MS - 100));
      expect(within(again).queryByText(FRAMES_UNREACHABLE)).toBeNull();
      await act(async () => vi.advanceTimersByTimeAsync(100));
      expect(within(again).getByText(FRAMES_UNREACHABLE)).toBeInTheDocument();
      playable(again.querySelector("video") as HTMLVideoElement);
      expect(within(again).queryByText(FRAMES_UNREACHABLE)).toBeNull();
      expect(within(again).getByRole("slider")).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
    void player;
  });

  it("says unreachable for a video whose address does not answer, though the browser says not supported", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false })));
    renderCard();
    const { dialog, player } = await openCover();
    Object.defineProperty(player, "error", { value: { code: 4 } });
    fireEvent.error(player);
    expect(await within(dialog).findByText(FRAMES_UNREACHABLE)).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("https://cdn.test/v1.mp4", expect.objectContaining({ headers: { Range: "bytes=0-0" } }));
  });

  it("releases the video when it closes, and keeps it in Strict Mode", async () => {
    renderCard("instagram", true);
    const { dialog, player } = await openCover();
    expect(player).toHaveAttribute("src", "https://cdn.test/v1.mp4");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(player).not.toHaveAttribute("src"));
    expect(HTMLMediaElement.prototype.load).toHaveBeenCalled();
  });

  it("loads only the facts of the video while an own image shows", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1" })];
    images = [image("c1")];
    renderCard();
    const { dialog, player } = await openCover("Change cover");
    expect(player).toHaveAttribute("preload", "metadata");
    fireEvent.click(within(dialog).getByRole("button", { name: "Use a frame instead" }));
    expect(player).toHaveAttribute("preload", "auto");
  });

  it("takes larger steps in a long video", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [{ ...video("v1"), metadata: { ...video("v1").metadata, duration_seconds: 600 } }],
      formats: [],
    } as never);
    renderCard();
    const { dialog, player } = await openCover();
    playable(player, 1080, 1920, { duration: 600 });
    expect(within(dialog).getByRole("slider")).toHaveAttribute("step", "1000");
    fireEvent.click(within(dialog).getByRole("button", { name: "A little later" }));
    expect(player.currentTime).toBe(1);
  });

  it("saves the last moment asked for even while the video is still seeking", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    Object.defineProperty(player, "seeking", { value: true, configurable: true });
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "3000" } });
    let at = -1;
    vi.mocked(frameToCover).mockImplementation(async (el) => {
      at = el.currentTime;
      return jpeg();
    });
    saveCover(dialog);
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(at).toBe(3);
    expect(puts()[0]).toMatchObject({ cover_offset_ms: 3000 });
  });

  it("never offers a moment past the end the server knows, and cannot save before the frames are there", async () => {
    renderCard();
    const { dialog, player } = await openCover();
    expect(within(dialog).getByRole("button", { name: "Save cover" })).toBeDisabled();
    playable(player, 1080, 1920, { duration: 24.5 });
    expect(within(dialog).getByRole("slider")).toHaveAttribute("max", "23900");
  });
});

describe("the card of a video post", () => {
  it("cannot be closed or saved twice while the dialog saves", async () => {
    let answer: () => void = () => undefined;
    const real = vi.mocked(campaignMediaApi.upload).getMockImplementation()!;
    vi.mocked(campaignMediaApi.upload).mockImplementation(async (...args) => {
      await new Promise<void>((r) => (answer = r));
      return real(...args);
    });
    renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    saveCover(dialog);
    await waitFor(() => expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1));
    const buttons = within(dialog).getAllByRole("button");
    fireEvent.click(buttons[buttons.length - 1]);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled();
    await act(async () => answer());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(campaignMediaApi.upload).toHaveBeenCalledTimes(1);
  });

  it("takes no second change while a trial change saves, not even a cover", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1", cover_offset_ms: 4200 })];
    vi.mocked(campaignMediaApi.setSelection).mockReturnValue(new Promise(() => undefined) as never);
    renderCard();
    const box = await screen.findByRole("checkbox", { name: "Post as a Trial Reel" });
    const remove = await screen.findByRole("button", { name: "Remove cover" });
    fireEvent.click(box);
    fireEvent.click(await screen.findByRole("radio", { name: /Instagram shares it/ }));
    fireEvent.click(box);
    fireEvent.click(screen.getByRole("button", { name: "Change cover" }));
    await tick();
    expect(remove).toBeDisabled();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(puts()).toEqual([{ platform: "instagram", items: [{ media_item_id: "v1" }], trial: "manual" }]);
  });

  it("saves only the Feed choice from the Feed checkbox", async () => {
    renderCard();
    fireEvent.click(await screen.findByRole("checkbox", { name: "Also show in the feed" }));
    await waitFor(() => expect(puts()).toEqual([{ platform: "instagram", items: [{ media_item_id: "v1" }], share_to_feed: false }]));
  });

  it("tells the page when the media picker saved", async () => {
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save media" }));
    await waitFor(() => expect(onMediaSaved).toHaveBeenCalledWith("instagram", "pending_approval"));
    expect(screen.queryByText(COVER_REMOVED)).toBeNull();
  });

  it("says the cover was removed with the video, after the picker and after Remove from post", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1", cover_offset_ms: 4200, trial: "manual" })];
    const first = renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "Choose from media" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: /v2\.mp4/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save media" }));
    expect(await screen.findByText(COVER_REMOVED)).toBeInTheDocument();
    first.unmount();

    posts = [leg("instagram", "reel", { cover_media_id: "c1", cover_offset_ms: 4200, trial: "manual" })];
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: /^Remove from post/ }));
    expect(await screen.findByText(COVER_REMOVED)).toBeInTheDocument();
    // Without a video there is nothing to try out.
    await waitFor(() => expect(screen.queryByRole("checkbox", { name: "Post as a Trial Reel" })).toBeNull());
  });

  it("names the video a frame came from when it is another one", async () => {
    posts = [leg("linkedin", "video", { media_refs: ["v2"], cover_media_id: "c1" })];
    images = [image("c1", "Frame at 0:04.2 of pruning-an-apple-tree.mp4")];
    renderCard("linkedin");
    expect(await screen.findByText("Frame of pruning-an-apple-tree.mp4")).toBeInTheDocument();
    // A wide cover is drawn lower than a tall one.
    expect(document.querySelector("[data-cover-image]")?.parentElement?.style.maxWidth).toBe("8rem");
  });

  it("can still remove the cover when the videos did not load", async () => {
    posts = [leg("instagram", "reel", { cover_media_id: "c1", cover_offset_ms: 4200 })];
    vi.mocked(campaignVideosApi.list).mockRejectedValue(new Error("offline"));
    renderCard();
    fireEvent.click(await screen.findByRole("button", { name: "Remove cover" }));
    expect(screen.queryByRole("button", { name: "Change cover" })).toBeNull();
    await waitFor(() => expect(puts()).toMatchObject([{ cover_media_id: null }]));
  });

  it("has no cover control until the video is ready", async () => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({
      items: [{ ...video("v1"), status: "pending", expires_at: "2999-01-01T00:00:00Z" }],
      formats: [],
    } as never);
    renderCard();
    await screen.findByText("v1.mp4");
    expect(document.querySelector("[data-video-cover]")).toBeNull();
  });

  it("shows the cover just saved in the player of the preview", async () => {
    const { client } = renderCard();
    const { dialog, player } = await openCover();
    playable(player);
    fireEvent.change(within(dialog).getByRole("slider"), { target: { value: "4200" } });
    saveCover(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    render(
      <QueryClientProvider client={client}>
        <DestinationCardBody
          campaignId="camp-1" platform="instagram" platformName="Instagram" state={posts[0]} readOnly
          feed={{ id: "f", value: "", onChange: vi.fn() }} onDraft={vi.fn()} videoIds={new Set(["v1"])}
          jobId={null} onJobStarted={vi.fn()} onJobSettled={vi.fn()}
        />
      </QueryClientProvider>,
    );
    await waitFor(() =>
      expect(screen.getByLabelText("Instagram Reel video: v1.mp4")).toHaveAttribute("poster", "https://cdn.test/up1.jpg"),
    );
  });

  it("shows the cover of a posted Reel in the player, with nothing to change", async () => {
    images = [image("c1")];
    const state = leg("instagram", "reel", { status: "published", locked: true, cover_media_id: "c1", cover_offset_ms: 4200, trial: "manual" });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <DestinationCardBody
          campaignId="camp-1" platform="instagram" platformName="Instagram" state={state} readOnly={false}
          feed={{ id: "f", value: "", onChange: vi.fn() }} onDraft={vi.fn()} videoIds={new Set(["v1"])}
          jobId={null} onJobStarted={vi.fn()} onJobSettled={vi.fn()}
        />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByLabelText("Instagram Reel video: v1.mp4")).toHaveAttribute("poster", "https://cdn.test/c1.jpg"));
    expect(campaignMediaApi.list).toHaveBeenCalledWith("camp-1");
    expect(screen.getByText("Cover: Frame at 0:04.2")).toBeInTheDocument();
    expect(
      screen.getByText("Shown to people who do not follow you until you share it with everyone in the Instagram app."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: /cover/i })).toBeNull();
  });
});
