import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { VideoFormatPreview } from "@/components/campaigns/VideoFormatPreview";
import { VideoPreviewPlayer, naturalRatio } from "@/components/campaigns/VideoPreviewPlayer";
import { useCampaignMediaItems } from "@/hooks/useCampaignMedia";
import { useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import type { CampaignPostFormatState, VideoAsset } from "@/lib/types";

vi.mock("@/hooks/useCampaignVideos", () => ({ useCampaignVideos: vi.fn() }));
vi.mock("@/hooks/useCampaignMedia", () => ({ useCampaignMediaItems: vi.fn() }));
vi.mock("@/hooks/useCampaignPostFormats", () => ({ useCampaignPostFormats: vi.fn() }));

function video(id = "v1", width = 1080, height = 1920): VideoAsset {
  return {
    id,
    status: "ready",
    url: `https://storage.example/campaign-videos/c1/${id}.mp4`,
    filename: `${id}.mp4`,
    created_at: "",
    expires_at: null,
    metadata: {
      duration_seconds: 42,
      width,
      height,
      rotation: 0,
      container: "mp4",
      video_codec: "h264",
      audio_codec: "aac",
      frame_rate: 30,
      byte_size: 12_000_000,
      has_audio: true,
    },
    fits: [],
  };
}

function leg(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "reel",
    available_formats: ["feed", "carousel", "story", "reel"],
    locked: true,
    status: "pending",
    content: { caption: "Reel caption", share_to_feed: true },
    media_refs: ["v1"],
    validation: { valid: true, messages: [] },
    publish_ready: true,
    ...overrides,
  };
}

function renderPreview(platform: string, platformLabel: string, formatState: CampaignPostFormatState, checks?: "full" | "summary") {
  return render(
    <VideoFormatPreview
      campaignId="c1"
      platform={platform}
      platformLabel={platformLabel}
      formatState={formatState}
      checks={checks}
    />,
  );
}

describe("VideoFormatPreview (Story 29.11)", () => {
  beforeEach(() => {
    vi.mocked(useCampaignVideos).mockReturnValue({
      data: { items: [video(), video("w1", 1920, 1080)] },
      isLoading: false,
      isError: false,
    } as never);
    vi.mocked(useCampaignMediaItems).mockReturnValue({
      data: { items: [{ id: "c1", url: "https://storage.example/cover.jpg", alt: null }] },
    } as never);
  });

  it("shows the cover a locked post was posted with, and no way to change it (Story 36-8b)", () => {
    renderPreview("instagram", "Instagram", leg({ status: "published", cover_media_id: "c1", cover_offset_ms: 4200 }));
    const player = screen.getByLabelText("Instagram Reel video: v1.mp4");
    expect(player).toHaveAttribute("poster", "https://storage.example/cover.jpg");
    expect(player).toHaveClass("object-cover");
    expect(screen.getByText("Cover: Frame at 0:04.2")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    // Once it plays, the whole video shows.
    fireEvent.play(player);
    expect(player).toHaveClass("object-contain");
  });

  it("says a post went out without its cover, and does not show that cover (Story 36-8b)", () => {
    renderPreview("x", "X", leg({ platform: "x", post_format: "video", status: "published", cover_media_id: "c1", cover_left_out: true }));
    expect(screen.getByText("Posted without your cover. X picked one instead.")).toBeInTheDocument();
    expect(screen.queryByText(/^Cover:/)).toBeNull();
    expect(screen.getByLabelText("X Video: v1.mp4")).not.toHaveAttribute("poster");
  });

  it.each([
    ["manual", "Shown to people who do not follow you until you share it with everyone in the Instagram app."],
    ["auto", "Shown first to people who do not follow you. Instagram shares it with everyone if it does well in its first 72 hours."],
  ] as const)("labels a posted Trial Reel above its player and says what %s means (Story 36-8b)", (trial, line) => {
    renderPreview("instagram", "Instagram", leg({ status: "published", trial }));
    const tag = screen.getByText("Trial Reel");
    expect(screen.getByText(line).parentElement).toHaveClass("text-ink");
    // Directly under the heading, so nobody watches the video before reading who sees it.
    const heading = screen.getByText("Preview: Instagram Reel");
    expect(heading.nextElementSibling).toContainElement(tag);
    const player = screen.getByLabelText("Instagram Reel video: v1.mp4");
    expect(tag.compareDocumentPosition(player) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // A trial is not in the Feed, so the Feed sentence would be wrong.
    expect(screen.queryByText(/Instagram Feed/)).toBeNull();
  });

  it("speaks of a trial that is still to come before it is posted (Story 36-8b)", () => {
    renderPreview("instagram", "Instagram", leg({ locked: false, trial: "auto" }));
    expect(screen.getByText("Instagram shares it with everyone if it does well.")).toBeInTheDocument();
  });

  it.each(["pending", "failed", "publishing"])("keeps the posted words for a published trial, not a %s one (Story 36-8b)", (status) => {
    renderPreview("instagram", "Instagram", leg({ status, trial: "manual" }));
    expect(screen.getByText("You share it with everyone yourself, in Instagram.")).toBeInTheDocument();
    expect(screen.queryByText(/in the Instagram app/)).toBeNull();
  });

  it("shows the whole video once it is sought, and asks for this Campaign's images (Story 36-8b)", () => {
    renderPreview("instagram", "Instagram", leg({ cover_media_id: "c1", cover_offset_ms: 4200 }));
    expect(useCampaignMediaItems).toHaveBeenLastCalledWith("c1", true);
    const player = screen.getByLabelText("Instagram Reel video: v1.mp4");
    fireEvent.seeking(player);
    expect(player).toHaveClass("object-contain");
  });

  describe("a video deleted after it was posted (Story 36-9)", () => {
    const reel = leg({ status: "published", permalink: "https://www.instagram.com/reel/1" });
    const posts = [
      reel,
      leg({ platform: "linkedin", post_format: "video", status: "published", permalink: "https://www.linkedin.com/1" }),
      // Not live, without an address, and with another video: no link.
      leg({ platform: "x", post_format: "video", permalink: "https://x.com/1" }),
      leg({ platform: "threads", post_format: "video", status: "published", permalink: null }),
      leg({ platform: "facebook_page", status: "published", media_refs: ["w1"], permalink: "https://facebook.com/1" }),
    ];

    function removed(width?: number, height?: number): VideoAsset {
      return { ...video("v1", width, height), status: "removed", url: null, removed_at: "2027-01-09T17:00:00Z" };
    }

    beforeEach(() => {
      vi.mocked(useCampaignVideos).mockReturnValue({ data: { items: [removed()] }, isLoading: false, isError: false } as never);
      vi.mocked(useCampaignPostFormats).mockReturnValue({ data: { posts } } as never);
    });

    it("shows its cover with a strip in the shape of the post, the day, and the live posts; no player", () => {
      const { container } = renderPreview("instagram", "Instagram", { ...reel, cover_media_id: "c1", cover_offset_ms: 4200 });
      expect(container.querySelector("video")).toBeNull();
      const cover = screen.getByRole("img", { name: "Cover of the deleted video" });
      expect(cover).toHaveAttribute("src", "https://storage.example/cover.jpg");
      // 16rem high at most, so 9rem wide.
      expect(cover.parentElement).toHaveStyle({ aspectRatio: String(9 / 16), maxWidth: "9.00rem" });
      const strip = screen.getByText("Video deleted");
      expect(strip).toHaveClass("bg-ink", "bottom-0");
      expect(strip.querySelector("svg")).not.toBeNull();
      expect(container.querySelector("figcaption")).toHaveTextContent(
        "Video deleted on 9 Jan 2027.We delete our copy after posting. Your post on Instagram is not affected.",
      );
      const links = screen.getAllByRole("link");
      expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
        ["Instagram Reel (opens in a new tab)", "https://www.instagram.com/reel/1"],
        ["LinkedIn Video (opens in a new tab)", "https://www.linkedin.com/1"],
      ]);
      for (const link of links) expect(link).toHaveAttribute("rel", "noopener noreferrer");
      expect(screen.queryByText(/no longer available|still being checked/)).toBeNull();
    });

    it("links this card's own post first", () => {
      renderPreview("linkedin", "LinkedIn", posts[1]);
      expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual([
        "LinkedIn Video (opens in a new tab)",
        "Instagram Reel (opens in a new tab)",
      ]);
    });

    it("gives a Story no link, and no other card a link to the Story", () => {
      const story = leg({ post_format: "story", status: "published", permalink: "https://www.instagram.com/stories/1" });
      const linkedin = posts[1];
      vi.mocked(useCampaignPostFormats).mockReturnValue({ data: { posts: [story, linkedin] } } as never);
      const { container, unmount } = renderPreview("instagram", "Instagram", story);
      expect(screen.queryByRole("link")).toBeNull();
      expect(container.querySelector("figcaption")).toHaveTextContent(
        "We delete our copy after posting. Stories show for 24 hours, so there is no live post to open.",
      );
      expect(screen.queryByText(/is not affected/)).toBeNull();
      unmount();
      renderPreview("linkedin", "LinkedIn", linkedin);
      expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual(["LinkedIn Video (opens in a new tab)"]);
    });

    it("shows a neutral tile in the shape of the video without a cover, also when the date cannot be read", () => {
      vi.mocked(useCampaignVideos).mockReturnValue({
        data: { items: [{ ...removed(1920, 1080), removed_at: null }] }, isLoading: false, isError: false,
      } as never);
      const { container } = renderPreview("linkedin", "LinkedIn", posts[1]);
      expect(screen.queryByRole("img")).toBeNull();
      expect(container.querySelector('[data-preview-frame="tile"]')).toHaveStyle({ aspectRatio: String(1920 / 1080) });
      expect(screen.getByText("Video deleted.")).toBeInTheDocument();
    });

    it("tells a post that is not out what to do", () => {
      renderPreview("x", "X", posts[2]);
      expect(
        screen.getByText("This video was deleted after it was posted. Upload it again to use it here."),
      ).toBeInTheDocument();
      expect(screen.getAllByRole("link")).toHaveLength(2);
    });
  });

  describe("the days before our copy of a posted video goes (Story 36-9)", () => {
    const show = (deletes_at: string | null, status: CampaignPostFormatState["status"]) => {
      vi.mocked(useCampaignVideos).mockReturnValue({
        data: { items: [{ ...video(), deletes_at }] }, isLoading: false, isError: false,
      } as never);
      return renderPreview("instagram", "Instagram", leg({ status }));
    };

    it("says under the player when it goes, that the post stays, and offers Download", () => {
      const { container } = show("2027-01-04T17:00:00Z", "published");
      expect(container.querySelector("video")).not.toBeNull();
      expect(container.querySelector('[data-video-deletes="v1"] p')).toHaveTextContent(
        "We delete our copy of this video on 4 Jan 2027. Your post on Instagram is not affected.",
      );
      expect(screen.getByRole("link", { name: "Download the video" })).toHaveAttribute(
        "href",
        "https://storage.example/campaign-videos/c1/v1.mp4?download=v1.mp4",
      );
    });

    it("says nothing without a day, or on a post that is not out", () => {
      const { container, unmount } = show(null, "published");
      expect(container.querySelector("[data-video-deletes]")).toBeNull();
      unmount();
      expect(show("2027-01-04T17:00:00Z", "pending").container.querySelector("[data-video-deletes]")).toBeNull();
    });
  });

  it("names a frame taken from another video (Story 36-8b)", () => {
    vi.mocked(useCampaignMediaItems).mockReturnValue({
      data: { items: [{ id: "c1", url: "https://storage.example/cover.jpg", alt: "Frame at 0:04.2 of pruning.mp4" }] },
    } as never);
    renderPreview("linkedin", "LinkedIn", leg({ platform: "linkedin", post_format: "video", cover_media_id: "c1" }));
    expect(screen.getByText("Cover: Frame of pruning.mp4")).toBeInTheDocument();
  });

  it("plays an Instagram Reel in a 9:16 frame with the post text beneath and the Feed choice", () => {
    renderPreview("instagram", "Instagram", leg());
    const region = screen.getByRole("region", { name: "Instagram Reel preview" });
    const player = screen.getByLabelText("Instagram Reel video: v1.mp4") as HTMLVideoElement;
    expect(player.tagName).toBe("VIDEO");
    expect(player).toHaveAttribute("src", "https://storage.example/campaign-videos/c1/v1.mp4");
    expect(player).toHaveAttribute("controls");
    expect(player).toHaveAttribute("preload", "metadata");
    expect(player).toHaveAttribute("playsinline");
    expect(player).not.toHaveAttribute("autoplay");
    expect(player).not.toHaveAttribute("loop");
    expect(player.closest("[data-preview-frame='vertical']")).not.toBeNull();
    // Facts from the verified metadata.
    expect(region).toHaveTextContent("42 seconds, 1080 by 1920");
    // The caption sits beneath the player.
    const caption = screen.getByText("Reel caption");
    expect(player.compareDocumentPosition(caption) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(region).toHaveTextContent("Shown in the Reels tab and the Instagram Feed.");
    expect(region).toHaveTextContent("Ready to publish.");
  });

  it("says a Reel not shared to Feed shows in the Reels tab only", () => {
    renderPreview("instagram", "Instagram", leg({ content: { caption: "", share_to_feed: false } }));
    expect(screen.getByText("Shown in the Reels tab only, not the Instagram Feed.")).toBeInTheDocument();
    expect(screen.getByText("No post text.")).toBeInTheDocument();
  });

  it("calls a Facebook Reel's text the post text and offers no Feed choice", () => {
    renderPreview("facebook_page", "Facebook", leg({ platform: "facebook_page" }));
    expect(screen.getByText("Post text")).toBeInTheDocument();
    expect(screen.queryByText(/Instagram Feed/)).toBeNull();
  });

  it("shows a video Story with the no-post-text note only when standing alone", () => {
    const story = leg({ post_format: "story", content: { caption: "", slides: [] }, media_limits: null });
    const { unmount } = renderPreview("facebook_page", "Facebook", story, "full");
    expect(screen.getByLabelText("Facebook Story video: v1.mp4").closest("[data-preview-frame='vertical']")).not.toBeNull();
    expect(screen.getByText("Facebook Stories show no post text. Only the video is published.")).toBeInTheDocument();
    expect(screen.queryByText("Post text")).toBeNull();
    unmount();
    renderPreview("facebook_page", "Facebook", story, "summary");
    expect(screen.queryByText(/show no post text/)).toBeNull();
  });

  it("frames an X video to its own shape with the post text above", () => {
    const x = leg({ platform: "x", post_format: "video", media_refs: ["w1"], content: { caption: "Watch this", share_to_feed: true } });
    renderPreview("x", "X", x);
    const player = screen.getByLabelText("X Video: w1.mp4");
    const frame = player.closest("[data-preview-frame='natural']") as HTMLElement;
    expect(frame).not.toBeNull();
    expect(frame.style.aspectRatio).toContain(String(16 / 9));
    expect(screen.getByText("Post text")).toBeInTheDocument();
    const text = screen.getByText("Watch this");
    expect(text.compareDocumentPosition(player) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText(/Feed/)).toBeNull();
  });

  it("shows the LinkedIn video title that will be sent", () => {
    const li = leg({ platform: "linkedin", post_format: "video", video_title: "Spring launch" });
    const { unmount } = renderPreview("linkedin", "LinkedIn", li);
    expect(screen.getByText("Video title")).toBeInTheDocument();
    expect(screen.getByText("Spring launch")).toBeInTheDocument();
    unmount();
    renderPreview("linkedin", "LinkedIn", leg({ platform: "linkedin", post_format: "video", video_title: null }));
    expect(screen.getByText("LinkedIn shows the campaign title, or the video file name, as the video title.")).toBeInTheDocument();
  });

  it("lists the fit messages standing alone and gives a short verdict while editable", () => {
    const bad = leg({
      validation: { valid: false, messages: ["This video is 3 minutes long. Instagram Reels can be at most 15 minutes long."], warnings: ["A note."] },
    });
    const { unmount } = renderPreview("instagram", "Instagram", bad, "full");
    expect(screen.getByText(/This video is 3 minutes long/)).toBeInTheDocument();
    expect(screen.getByText("A note.")).toBeInTheDocument();
    unmount();
    renderPreview("instagram", "Instagram", bad, "summary");
    expect(screen.queryByText(/This video is 3 minutes long/)).toBeNull();
    expect(screen.getByText(/The checks are listed below/)).toBeInTheDocument();
  });

  it("shows the durable publish state next to the preview", () => {
    renderPreview(
      "x",
      "X",
      leg({ platform: "x", post_format: "video", publish_activity: { phase: "processing", in_flight: true, percent: 47 } }),
    );
    const line = document.querySelector("[data-preview-activity='processing']");
    expect(line).toHaveTextContent("X: processing the video, 40 percent done.");
  });

  it("shows the publish state only for single-video legs, as a live status line", () => {
    const story = leg({ post_format: "story", content: { caption: "", slides: [] }, publish_activity: { phase: "processing", in_flight: true } });
    const { unmount } = renderPreview("instagram", "Instagram", story);
    expect(document.querySelector("[data-preview-activity]")).toBeNull();
    unmount();
    renderPreview("instagram", "Instagram", leg({ publish_activity: { phase: "published", in_flight: false } }));
    const line = document.querySelector("[data-preview-activity='published']");
    expect(line).toHaveAttribute("role", "status");
    expect(line).toHaveTextContent("Instagram: video published.");
  });

  it("says a chosen video that is not ready yet is still being checked", () => {
    vi.mocked(useCampaignVideos).mockReturnValue({
      data: { items: [{ ...video(), status: "pending" }] },
      isLoading: false,
      isError: false,
    } as never);
    renderPreview("instagram", "Instagram", leg());
    expect(screen.getByText(/is still being checked/)).toBeInTheDocument();
    expect(document.querySelector("video")).toBeNull();
  });

  it("stays quiet while editable when there is nothing to play (the picker says why)", () => {
    vi.mocked(useCampaignVideos).mockReturnValue({ data: undefined, isLoading: true, isError: false } as never);
    renderPreview("instagram", "Instagram", leg(), "summary");
    expect(screen.queryByText("Loading the video preview.")).toBeNull();
    expect(screen.getByRole("region", { name: "Instagram Reel preview" })).toBeInTheDocument();
  });

  it("handles no choice, loading, a failed list and a removed video plainly", () => {
    const { unmount } = renderPreview("instagram", "Instagram", leg({ media_refs: [] }));
    expect(screen.getByText("No video is chosen for this Instagram Reel yet.")).toBeInTheDocument();
    unmount();
    vi.mocked(useCampaignVideos).mockReturnValue({ data: undefined, isLoading: true, isError: false } as never);
    const second = renderPreview("instagram", "Instagram", leg());
    expect(screen.getByText("Loading the video preview.")).toBeInTheDocument();
    second.unmount();
    vi.mocked(useCampaignVideos).mockReturnValue({ data: undefined, isLoading: false, isError: true } as never);
    const third = renderPreview("instagram", "Instagram", leg());
    expect(screen.getByText(/could not load, so the preview cannot show/)).toBeInTheDocument();
    third.unmount();
    vi.mocked(useCampaignVideos).mockReturnValue({ data: { items: [] }, isLoading: false, isError: false } as never);
    renderPreview("instagram", "Instagram", leg());
    expect(screen.getByText("The video chosen for this Instagram Reel is no longer available.")).toBeInTheDocument();
    expect(document.querySelector("video")).toBeNull();
  });
});

describe("VideoPreviewPlayer (Story 29.11)", () => {
  const observers: { cb: ResizeObserverCallback }[] = [];
  const OriginalResizeObserver = globalThis.ResizeObserver;

  beforeEach(() => {
    observers.length = 0;
    globalThis.ResizeObserver = class {
      cb: ResizeObserverCallback;
      constructor(cb: ResizeObserverCallback) {
        this.cb = cb;
        observers.push(this);
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
  });

  afterEach(() => {
    globalThis.ResizeObserver = OriginalResizeObserver;
    vi.unstubAllGlobals();
  });

  function setup() {
    render(<VideoPreviewPlayer video={video()} label="Instagram Reel video: v1.mp4" frame="vertical" />);
    const el = screen.getByLabelText("Instagram Reel video: v1.mp4") as HTMLVideoElement;
    const pause = vi.fn();
    Object.defineProperty(el, "pause", { value: pause });
    let paused = false;
    Object.defineProperty(el, "paused", { get: () => paused });
    let rects = 1;
    Object.defineProperty(el, "getClientRects", { value: () => ({ length: rects }) });
    return {
      el,
      pause,
      hide() {
        rects = 0;
      },
      setPlaying(playing: boolean) {
        paused = !playing;
      },
    };
  }

  it("pauses when its pane is hidden by the mobile tab strip", () => {
    const { pause, hide, setPlaying } = setup();
    setPlaying(true);
    act(() => observers[0].cb([], observers[0] as never));
    expect(pause).not.toHaveBeenCalled();
    hide();
    act(() => observers[0].cb([], observers[0] as never));
    expect(pause).toHaveBeenCalledTimes(1);
  });

  it("undoes a play that starts while hidden", () => {
    const { el, pause, hide, setPlaying } = setup();
    hide();
    setPlaying(true);
    fireEvent.play(el);
    expect(pause).toHaveBeenCalledTimes(1);
  });

  it("shows a plain message and a link when the browser cannot play the file", async () => {
    const { el } = setup();
    fireEvent.error(el);
    expect(await screen.findByText("This browser cannot play this video here. It can still be published.")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Open the video file/ });
    expect(link).toHaveAttribute("href", "https://storage.example/campaign-videos/c1/v1.mp4");
    expect(link).toHaveAttribute("target", "_blank");
    expect(document.querySelector("video")).toBeNull();
  });

  it("says a file that could not be fetched could not load, not that it cannot play", async () => {
    const { el } = setup();
    Object.defineProperty(el, "error", { value: { code: 2 } });
    fireEvent.error(el);
    expect(await screen.findByText("The video could not load here. Check your connection, then reload the page.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open the video file/ })).toBeInTheDocument();
  });

  it.each([
    ["is there", async () => ({ ok: true }), /cannot play this video here/],
    ["is gone", async () => ({ ok: false }), /could not load here/],
    ["cannot be reached", async () => Promise.reject(new TypeError("offline")), /could not load here/],
  ])("asks for the file on error 4, and when it %s says so (Story 36-8b)", async (_name, answer, words) => {
    const fetchMock = vi.fn(answer);
    vi.stubGlobal("fetch", fetchMock);
    const { el } = setup();
    Object.defineProperty(el, "error", { value: { code: 4 } });
    fireEvent.error(el);
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      "https://storage.example/campaign-videos/c1/v1.mp4",
      expect.objectContaining({ headers: { Range: "bytes=0-0" } }),
    );
  });

  it("pauses during playback when hidden even without ResizeObserver events", () => {
    const { el, pause, hide, setPlaying } = setup();
    setPlaying(true);
    hide();
    fireEvent.timeUpdate(el);
    expect(pause).toHaveBeenCalledTimes(1);
  });

  it("caps a tall natural frame at the vertical frame's height", () => {
    render(<VideoPreviewPlayer video={video("t", 1000, 3000)} label="Tall natural" frame="natural" />);
    const frame = screen.getByLabelText("Tall natural").closest("[data-preview-frame='natural']") as HTMLElement;
    expect(frame.style.maxWidth).toBe("15rem");
  });

  it("treats a video with no picture size as unplayable (no decoder)", () => {
    const { el } = setup();
    Object.defineProperty(el, "videoWidth", { value: 0 });
    fireEvent.loadedMetadata(el);
    expect(document.querySelector("[data-video-unplayable]")).not.toBeNull();
  });

  it("clamps a natural frame between 9:16 and 16:9", () => {
    expect(naturalRatio(video("a", 1920, 1080))).toBeCloseTo(16 / 9);
    expect(naturalRatio(video("a", 3000, 1000))).toBeCloseTo(16 / 9);
    expect(naturalRatio(video("a", 1000, 3000))).toBeCloseTo(9 / 16);
    expect(naturalRatio(video("a", 1080, 1080))).toBe(1);
    expect(naturalRatio({ ...video(), metadata: null })).toBeCloseTo(16 / 9);
  });
});
