import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { MediaFormatPreview } from "@/components/campaigns/MediaFormatPreview";
import { useCampaignMediaItems } from "@/hooks/useCampaignMedia";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import type { CampaignPostFormatState, MediaItem } from "@/lib/types";

vi.mock("@/hooks/useCampaignMedia", () => ({ useCampaignMediaItems: vi.fn() }));
vi.mock("@/hooks/useCampaignVideos", () => ({ useCampaignVideos: vi.fn() }));
vi.mock("@/hooks/useCampaignPostFormats", () => ({ useCampaignPostFormats: vi.fn(() => ({ data: undefined })) }));

function item(id: string, alt: string | null = null): MediaItem {
  return { id, url: `https://cdn.example/${id}.jpg`, alt, media_type: "image", position: 0, created_at: "" };
}

const POOL = [item("a", "Pool alt A"), item("b"), item("c"), item("d")];

function state(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "carousel",
    available_formats: ["feed", "carousel", "story"],
    locked: false,
    status: "pending_approval",
    content: {
      caption: "Launch caption",
      slides: [{ caption: "First description" }, { caption: null }, { caption: "Third description" }],
    },
    media_refs: ["c", "a", "b"],
    media_limits: { min_items: 2, max_items: 20 },
    validation: { valid: true, messages: [] },
    publish_ready: true,
    ...overrides,
  };
}

function renderPreview(platform: string, platformLabel: string, formatState: CampaignPostFormatState, checks?: "full" | "summary") {
  return render(
    <MediaFormatPreview
      campaignId="c1"
      platform={platform}
      platformLabel={platformLabel}
      formatState={formatState}
      checks={checks}
    />
  );
}

describe("MediaFormatPreview (Story 28.11)", () => {
  beforeEach(() => {
    vi.mocked(useCampaignMediaItems).mockReturnValue({ data: { items: POOL }, isLoading: false } as never);
    vi.mocked(useCampaignVideos).mockReturnValue({ data: undefined } as never);
  });

  it("previews an Instagram Carousel as ordered slides with alt text and the post text", () => {
    renderPreview("instagram", "Instagram", state());
    const viewer = screen.getByRole("region", { name: "Instagram Carousel slides" });
    const position = screen.getByTestId("slide-position");
    expect(position).toHaveTextContent("Image 1 of 3");
    expect(position).toHaveAttribute("aria-live", "polite");
    // media_refs order: c first, with the user's text as alt text.
    const first = within(viewer).getByRole("img");
    expect(first).toHaveAttribute("src", "https://cdn.example/c.jpg");
    expect(first).toHaveAttribute("alt", "First description");
    expect(viewer).toHaveTextContent("Alt text");
    expect(screen.getByText("Launch caption")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next image" }));
    expect(position).toHaveTextContent("Image 2 of 3");
    // No per-image text: the pool alt is used, and the empty description says so.
    expect(within(viewer).getByRole("img")).toHaveAttribute("alt", "Pool alt A");
    expect(viewer).toHaveTextContent("No alt text.");

    fireEvent.keyDown(viewer, { key: "ArrowRight" });
    expect(position).toHaveTextContent("Image 3 of 3");
    fireEvent.keyDown(viewer, { key: "ArrowRight" });
    expect(position).toHaveTextContent("Image 3 of 3");
    fireEvent.keyDown(viewer, { key: "Home" });
    expect(position).toHaveTextContent("Image 1 of 3");
    expect(screen.getByRole("button", { name: "Previous image" })).toHaveAttribute("aria-disabled", "true");
  });

  it("previews an X Multi-image as an ordered grid and never shows per-image text as sent", () => {
    renderPreview(
      "x",
      "X",
      state({
        platform: "x",
        post_format: "multi_image",
        media_limits: {
          min_items: 1,
          max_items: 4,
          slide_caption_hint: "X does not show a caption on each image.",
        },
      })
    );
    const grid = screen.getByRole("list", { name: /Images in X order/ });
    const imgs = within(grid).getAllByRole("img");
    expect(imgs.map((i) => i.getAttribute("src"))).toEqual([
      "https://cdn.example/c.jpg",
      "https://cdn.example/a.jpg",
      "https://cdn.example/b.jpg",
    ]);
    expect(screen.queryByText("First description")).not.toBeInTheDocument();
    expect(imgs[0]).toHaveAttribute("alt", "Image 1 of 3");
    expect(screen.getByText("X does not show a caption on each image.")).toBeInTheDocument();
    expect(screen.getByText("Launch caption")).toBeInTheDocument();
  });

  it("previews a LinkedIn Multi-image as ordered images with alt text", () => {
    renderPreview("linkedin", "LinkedIn", state({ platform: "linkedin", post_format: "multi_image" }));
    const list = screen.getByRole("list", { name: "Images in LinkedIn order" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent("Image 1 of 3");
    expect(items[0]).toHaveTextContent("Alt text");
    expect(items[0]).toHaveTextContent("First description");
    expect(items[1]).toHaveTextContent("No alt text.");
  });

  it("previews a Story as one 9:16 frame with the plain no-caption note", () => {
    const { container } = renderPreview(
      "facebook_page",
      "Facebook",
      state({
        platform: "facebook_page",
        post_format: "story",
        media_refs: ["b"],
        content: { caption: "", slides: [{ caption: null }] },
        media_limits: {
          min_items: 1,
          max_items: 1,
          text_supported: false,
          text_note: "Facebook Stories do not show a caption or text on the image.",
        },
      })
    );
    expect(container.querySelector('[data-preview-frame="story"]')).toHaveClass("aspect-[9/16]");
    expect(screen.getByRole("img")).toHaveAttribute("alt", "Facebook Story image");
    expect(screen.getByText(/do not show a caption/)).toBeInTheDocument();
    expect(screen.queryByText("Post text")).not.toBeInTheDocument();
  });

  it("lists every check in full mode and gives the verdict only in summary mode", () => {
    const invalid = state({
      validation: { valid: false, messages: ["An Instagram Carousel needs at least 2 images."] },
    });
    const { unmount } = renderPreview("instagram", "Instagram", invalid, "full");
    expect(screen.getByText("Needs attention before publishing")).toBeInTheDocument();
    expect(screen.getByText("An Instagram Carousel needs at least 2 images.")).toBeInTheDocument();
    unmount();
    renderPreview("instagram", "Instagram", invalid, "summary");
    expect(screen.getByText(/The checks are listed below/)).toBeInTheDocument();
    expect(screen.queryByText("An Instagram Carousel needs at least 2 images.")).not.toBeInTheDocument();
  });

  it("says ready, published, or not available in plain words", () => {
    const { unmount } = renderPreview("instagram", "Instagram", state());
    expect(screen.getByText(/Ready to publish/)).toBeInTheDocument();
    unmount();
    const second = renderPreview("instagram", "Instagram", state({ status: "published", locked: true }));
    expect(screen.getByText("Published on Instagram.")).toBeInTheDocument();
    second.unmount();
    renderPreview("instagram", "Instagram", state({ publish_ready: false }));
    expect(screen.getByText("Instagram Carousel publishing is not available yet.")).toBeInTheDocument();
  });

  it("keeps the viewer in range when the selection shrinks under it", () => {
    const { rerender } = renderPreview("instagram", "Instagram", state());
    fireEvent.keyDown(screen.getByRole("region", { name: "Instagram Carousel slides" }), { key: "End" });
    expect(screen.getByTestId("slide-position")).toHaveTextContent("Image 3 of 3");
    rerender(
      <MediaFormatPreview
        campaignId="c1"
        platform="instagram"
        platformLabel="Instagram"
        formatState={state({ media_refs: ["c", "a"], content: { caption: "", slides: [{ caption: null }, { caption: null }] } })}
      />
    );
    expect(screen.getByTestId("slide-position")).toHaveTextContent("Image 1 of 2");
  });

  it("lays out 2 and 4 X images in one grid and caps an over-limit selection at the API maximum", () => {
    const x = (refs: string[]) =>
      state({
        platform: "x",
        post_format: "multi_image",
        media_refs: refs,
        content: { caption: "", slides: refs.map(() => ({ caption: null })) },
        media_limits: { min_items: 1, max_items: 4 },
      });
    const first = renderPreview("x", "X", x(["a", "b"]));
    expect(screen.getByRole("list", { name: /Images in X order, 2 in all/ })).toHaveClass("grid-rows-1");
    first.unmount();
    const second = renderPreview("x", "X", x(["a", "b", "c", "d"]));
    expect(screen.getByRole("list", { name: /Images in X order, 4 in all/ })).toHaveClass("grid-rows-2");
    second.unmount();
    renderPreview("x", "X", x(["a", "b", "c", "d", "a"]));
    expect(within(screen.getByRole("list", { name: /Images in X order, 4 in all/ })).getAllByRole("img")).toHaveLength(4);
    expect(screen.getByTestId("x-over-limit")).toHaveTextContent("1 more image is selected than X allows.");
  });

  it("names a failed publish and a failed pool load plainly", () => {
    vi.mocked(useCampaignMediaItems).mockReturnValue({ data: undefined, isLoading: false, isError: true } as never);
    renderPreview("linkedin", "LinkedIn", state({ platform: "linkedin", post_format: "multi_image", status: "failed" }));
    expect(screen.getByText("The last attempt to publish on LinkedIn did not succeed.")).toBeInTheDocument();
    expect(screen.getByText(/can be published again/)).toBeInTheDocument();
    expect(screen.getAllByText("Images could not load")).toHaveLength(3);
  });

  it("leaves the Story note and the not-available notice to the editable manager in summary mode", () => {
    const story = state({
      platform: "instagram",
      post_format: "story",
      media_refs: ["b"],
      content: { caption: "", slides: [{ caption: null }] },
      media_limits: { min_items: 1, max_items: 1, text_supported: false, text_note: "Stories note." },
      publish_ready: false,
    });
    renderPreview("instagram", "Instagram", story, "summary");
    expect(screen.queryByText("Stories note.")).not.toBeInTheDocument();
    expect(screen.queryByText(/not available yet/)).not.toBeInTheDocument();
  });

  it("handles an empty selection and an image missing from the pool", () => {
    const { unmount } = renderPreview("instagram", "Instagram", state({ media_refs: [] }));
    expect(screen.getByText("No images are selected for this post yet.")).toBeInTheDocument();
    unmount();
    renderPreview("linkedin", "LinkedIn", state({ platform: "linkedin", post_format: "multi_image", media_refs: ["gone"] }));
    expect(screen.getByText("Image unavailable")).toBeInTheDocument();
  });

  it("uses no em-dash, double-dash, or exclamation marker in its copy", () => {
    const { container } = renderPreview(
      "instagram",
      "Instagram",
      state({ validation: { valid: false, messages: ["Plain message."] } })
    );
    expect(container.textContent).not.toMatch(/—|--|!/);
  });
});


describe("MediaFormatPreview, Threads Carousel (Story 29.10)", () => {
  beforeEach(() => {
    vi.mocked(useCampaignMediaItems).mockReturnValue({ data: { items: POOL }, isLoading: false } as never);
    vi.mocked(useCampaignVideos).mockReturnValue({
      data: {
        items: [
          {
            id: "v1", status: "ready", url: "https://store.example/v1.mp4", filename: "launch.mp4",
            created_at: "", expires_at: null, fits: [],
            metadata: { duration_seconds: 42, width: 1080, height: 1920, rotation: 0, container: "mp4",
              video_codec: "h264", audio_codec: "aac", frame_rate: 30, byte_size: 1000, has_audio: true },
          },
        ],
      },
    } as never);
  });

  it("shows an image item and plays a video item in place (Story 29.11)", () => {
    const threads = state({
      platform: "threads",
      media_refs: ["a", "v1"],
      content: { caption: "Threads text", slides: [{ caption: null }, { caption: "Keep this" }] },
      media_limits: { min_items: 2, max_items: 20, slide_caption_hint: "Threads does not show a caption on each item." },
    });
    renderPreview("threads", "Threads", threads);
    const viewer = screen.getByRole("region", { name: "Threads Carousel items" });
    expect(within(viewer).getByRole("img")).toHaveAttribute("src", "https://cdn.example/a.jpg");
    expect(screen.getByText("Threads text")).toBeInTheDocument();
    expect(screen.getByText("Threads does not show a caption on each item.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next item" }));
    const player = within(viewer).getByLabelText("Threads Carousel item 2 of 2, video: launch.mp4");
    expect(player.tagName).toBe("VIDEO");
    expect(viewer).toHaveTextContent("42 seconds");
    expect(viewer).toHaveTextContent("Note (not published)");
    // Only the current slide is rendered, so only its video is loaded.
    expect(viewer.querySelectorAll("video")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Previous item" }));
    expect(viewer.querySelectorAll("video")).toHaveLength(0);
  });

  it("says when a posted video goes, and in its place that it was deleted (Story 36-9)", () => {
    const posted = state({
      platform: "threads",
      status: "published",
      permalink: "https://www.threads.net/1",
      media_refs: ["v1", "a"],
      content: { caption: "Threads text", slides: [{ caption: null }, { caption: null }] },
    });
    const list = (extra: object) =>
      vi.mocked(useCampaignVideos).mockReturnValue({
        data: { items: [{ id: "v1", status: "ready", url: "https://store.example/v1.mp4", filename: "launch.mp4",
          created_at: "", expires_at: null, fits: [], metadata: null, ...extra }] },
      } as never);
    list({ deletes_at: "2027-01-04T17:00:00Z" });
    const { container, unmount } = renderPreview("threads", "Threads", posted);
    expect(container.querySelector('[data-video-deletes="v1"]')).toHaveTextContent(
      "We delete our copy of this video on 4 Jan 2027. Your post on Threads is not affected.",
    );
    unmount();
    list({ status: "removed", url: null, removed_at: "2027-01-04T17:00:00Z" });
    const after = renderPreview("threads", "Threads", posted).container;
    expect(after.querySelector("video")).toBeNull();
    expect(after.querySelector('[data-video-removed="v1"]')).toHaveTextContent("Video deleted on 4 Jan 2027.");
    expect(screen.getByRole("link", { name: /Threads Carousel/ })).toHaveAttribute("href", "https://www.threads.net/1");
  });
});
