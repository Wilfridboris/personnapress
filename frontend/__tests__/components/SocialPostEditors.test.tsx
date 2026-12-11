import { describe, it, expect, vi, beforeEach } from "vitest";
import { createRef, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { SocialPostEditors, type SocialPostEditorsHandle } from "@/components/campaigns/SocialPostEditors";
import { campaignsApi } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    patch: vi.fn(),
    getPostFormats: vi.fn().mockResolvedValue({ posts: [] }),
    setPostFormat: vi.fn(),
  },
  APIError: class APIError extends Error {},
}));

const mockAddToast = vi.fn();
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: typeof mockAddToast }) => unknown) =>
    selector({ addToast: mockAddToast }),
}));

// Stub the drafting/preview children so these tests isolate the composer's
// branch-selection wiring (Story 27.7) without the polling machinery.
vi.mock("@/components/campaigns/FormatDraftingIndicator", () => ({
  FormatDraftingIndicator: ({
    format,
    onComplete,
    onError,
  }: {
    format: string;
    onComplete?: () => void;
    onError?: (message: string) => void;
  }) => (
    <div data-testid="drafting-indicator">
      drafting {format}
      <button type="button" onClick={() => onComplete?.()}>finish draft</button>
      <button type="button" onClick={() => onError?.("Drafting failed.")}>fail draft</button>
    </div>
  ),
}));
vi.mock("@/components/campaigns/MediaItemsManager", () => ({
  MediaItemsManager: ({ platform, readOnly }: { platform: string; readOnly?: boolean }) => (
    <div data-testid={`media-manager-${platform}`}>
      media manager {platform} {readOnly ? "read-only" : "editable"}
    </div>
  ),
}));
vi.mock("@/components/campaigns/LegVideoPicker", () => ({
  LegVideoPicker: ({
    platform,
    readOnly,
    withFeedChoice = true,
    captionLabel = "Caption",
  }: {
    platform: string;
    readOnly?: boolean;
    withFeedChoice?: boolean;
    captionLabel?: string;
  }) => (
    <div data-testid={`leg-video-${platform}`}>
      video picker {platform} {readOnly ? "read-only" : "editable"} {withFeedChoice ? "feed-choice" : "no-feed-choice"}{" "}
      label:{captionLabel}
    </div>
  ),
}));
vi.mock("@/components/campaigns/VideoFormatPreview", () => ({
  VideoFormatPreview: ({ platform, checks }: { platform: string; checks?: string }) => (
    <div data-testid={`video-preview-${platform}`}>video preview {platform} {checks}</div>
  ),
}));
vi.mock("@/components/campaigns/MediaFormatPreview", () => ({
  MediaFormatPreview: ({ platform, checks }: { platform: string; checks?: string }) => (
    <div data-testid={`media-preview-${platform}`}>media preview {platform} {checks}</div>
  ),
}));
vi.mock("@/components/campaigns/FormatDraftPreview", () => ({
  FormatDraftPreview: ({ format, platform }: { format: string; platform?: string }) => (
    <div data-testid="draft-preview">preview {format} {platform ?? "x"}</div>
  ),
}));

function withQueryClient(ui: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{ui}</QueryClientProvider>;
}

function renderEditors(overrides?: Partial<React.ComponentProps<typeof SocialPostEditors>>) {
  return render(
    withQueryClient(
      <SocialPostEditors
        campaignId="camp-1"
        initialXPost=""
        initialLinkedInPost=""
        readOnly={false}
        {...overrides}
      />
    )
  );
}


/** The X post editor section, or null when it is not shown. */
function xSection(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-social-section="x"]');
}

describe("SocialPostEditors", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // clearAllMocks keeps a persistent mockResolvedValue from an earlier test;
    // reset the post-formats default so it cannot leak between tests.
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [] } as never);
    // JSDOM does not implement CSS.supports — stub it to return false so JS fallback runs
    Object.defineProperty(globalThis, "CSS", {
      value: { supports: vi.fn().mockReturnValue(false) },
      writable: true,
      configurable: true,
    });
  });

  it("tags each platform section with data-social-section for the mobile tabs (Story 22.3)", () => {
    const { container } = renderEditors({
      metaContext: { threads: true, instagram: true, facebook_page: true },
    });
    const sections = Array.from(container.querySelectorAll("[data-social-section]")).map(
      (el) => el.getAttribute("data-social-section"),
    );
    expect(sections).toEqual(["x", "linkedin", "instagram", "facebook", "threads"]);
    expect(
      container.querySelector('[data-social-section="x"] textarea#x-post'),
    ).not.toBeNull();
  });

  it("renders X counter as '0 / 280' on init with empty post", () => {
    renderEditors({ initialXPost: "" });
    expect(screen.getByText("0 / 280")).toBeInTheDocument();
  });

  it("updates X counter as user types", () => {
    renderEditors({ initialXPost: "" });
    const textarea = screen.getByLabelText("X post content");
    fireEvent.change(textarea, { target: { value: "hello" } });
    expect(screen.getByText("5 / 280")).toBeInTheDocument();
  });

  it("X counter turns danger color when length >= 267", () => {
    renderEditors({ initialXPost: "" });
    const textarea = screen.getByLabelText("X post content");
    const longText = "a".repeat(267);
    fireEvent.change(textarea, { target: { value: longText } });
    const counter = screen.getByText("267 / 280");
    expect(counter.className).toContain("text-danger");
  });

  it("X counter returns to graphite when below the 95% danger threshold", () => {
    // Danger begins at 95% capacity (266 chars). 265 is below, so graphite;
    // 266 is exactly at the threshold, so danger.
    renderEditors({ initialXPost: "" });
    const textarea = screen.getByLabelText("X post content");
    fireEvent.change(textarea, { target: { value: "a".repeat(266) } });
    const atThreshold = screen.getByText("266 / 280");
    expect(atThreshold.className).toContain("text-danger");

    fireEvent.change(textarea, { target: { value: "a".repeat(265) } });
    const belowThreshold = screen.getByText("265 / 280");
    expect(belowThreshold.className).not.toContain("text-danger");
    expect(belowThreshold.className).toContain("text-graphite");
  });

  it("LinkedIn counter turns danger at >= 2850 (95% of 3000)", () => {
    renderEditors({ initialLinkedInPost: "" });
    const textarea = screen.getByLabelText("LinkedIn post content");
    const longText = "a".repeat(2850);
    fireEvent.change(textarea, { target: { value: longText } });
    const counter = screen.getByText("2850 / 3000");
    expect(counter.className).toContain("text-danger");
  });

  it("Save button is visible but disabled when not dirty", () => {
    renderEditors();
    const btn = screen.getByRole("button", { name: /save posts/i });
    expect(btn).toBeInTheDocument();
    expect(btn).toBeDisabled();
  });

  it("Save button becomes enabled after typing", () => {
    renderEditors();
    const textarea = screen.getByLabelText("X post content");
    fireEvent.change(textarea, { target: { value: "new content" } });
    expect(screen.getByRole("button", { name: /save posts/i })).toBeEnabled();
  });

  it("Save calls campaignsApi.patch with all five fields", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);

    renderEditors({ initialXPost: "original", initialLinkedInPost: "orig-li" });
    const xTextarea = screen.getByLabelText("X post content");
    fireEvent.change(xTextarea, { target: { value: "updated x" } });

    fireEvent.click(screen.getByRole("button", { name: /save posts/i }));

    await waitFor(() => {
      expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", {
        x_post: "updated x",
        linkedin_post: "orig-li",
        instagram_caption: "",
        facebook_post: "",
        threads_post: "",
      });
    });
  });

  it("shows success toast on save success", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);

    renderEditors();
    fireEvent.change(screen.getByLabelText("X post content"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /save posts/i }));

    await waitFor(() => {
      expect(mockAddToast).toHaveBeenCalledWith("Posts saved.", "success");
    });
  });

  it("shows error toast on save failure", async () => {
    vi.mocked(campaignsApi.patch).mockRejectedValue(new Error("Network error"));

    renderEditors();
    fireEvent.change(screen.getByLabelText("X post content"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /save posts/i }));

    await waitFor(() => {
      expect(mockAddToast).toHaveBeenCalledWith("Failed to save posts.", "error");
    });
  });

  it("readOnly=true disables textareas and hides counters and save button", () => {
    renderEditors({ readOnly: true, initialXPost: "hello", initialLinkedInPost: "world" });
    const xTextarea = screen.getByLabelText("X post content");
    const liTextarea = screen.getByLabelText("LinkedIn post content");
    expect(xTextarea).toBeDisabled();
    expect(liTextarea).toBeDisabled();
    expect(screen.queryByText(/\/ 280/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\/ 1500/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /save/i })).not.toBeInTheDocument();
  });

  it("renders no image preview of its own (the Media tray shows the images)", () => {
    renderEditors({});
    expect(screen.queryByRole("img", { name: "Campaign image" })).not.toBeInTheDocument();
  });

  it("getCurrentValues ref returns current textarea values for all five fields", () => {
    const ref = createRef<SocialPostEditorsHandle>();
    render(
      withQueryClient(
        <SocialPostEditors
          campaignId="camp-1"
          initialXPost="init-x"
          initialLinkedInPost="init-li"
          initialInstagramCaption="init-ig"
          initialFacebookPost="init-fb"
          initialThreadsPost="init-th"
          ref={ref}
        />
      )
    );
    const xTextarea = screen.getByLabelText("X post content");
    fireEvent.change(xTextarea, { target: { value: "new-x" } });
    expect(ref.current?.getCurrentValues()).toEqual({
      x_post: "new-x",
      linkedin_post: "init-li",
      instagram_caption: "init-ig",
      facebook_post: "init-fb",
      threads_post: "init-th",
    });
  });

  // AC 6: Instagram section visibility driven by connection state

  it("shows Instagram section when instagram connected", () => {
    renderEditors({ metaContext: { instagram: true } });
    expect(screen.getByLabelText("Instagram post content")).toBeInTheDocument();
  });

  it("hides Instagram section when instagram not connected", () => {
    renderEditors({ metaContext: { instagram: false } });
    expect(screen.queryByLabelText("Instagram post content")).not.toBeInTheDocument();
  });

  it("hides Instagram section when metaContext is undefined", () => {
    renderEditors({ metaContext: undefined });
    expect(screen.queryByLabelText("Instagram post content")).not.toBeInTheDocument();
  });

  it("shows Instagram section with empty textarea when the post text is null but instagram connected", () => {
    renderEditors({
      metaContext: { instagram: true },
      initialInstagramCaption: null,
      hasFeaturedImage: true,
    });
    const textarea = screen.getByLabelText("Instagram post content");
    expect(textarea).toBeInTheDocument();
    expect(textarea).toHaveValue("");
  });

  it("shows the Instagram post warning when the Campaign has no featured image", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        { platform: "instagram", post_format: "feed", available_formats: ["feed"], locked: false, media_refs: [] },
      ],
    } as never);
    renderEditors({ hasFeaturedImage: false, metaContext: { instagram: true } });
    expect(
      await screen.findByText("An Instagram post needs a featured image. Add one, or pick another format."),
    ).toBeInTheDocument();
  });

  it("does not warn when the Campaign has a featured image (review item 11)", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "instagram",
          post_format: "feed",
          available_formats: ["feed", "carousel"],
          locked: false,
          media_refs: [],
        },
      ],
    } as never);
    renderEditors({ hasFeaturedImage: true, metaContext: { instagram: true } });
    await screen.findByRole("radiogroup", { name: "Post format for instagram" });
    expect(screen.queryByText(/needs a featured image/i)).not.toBeInTheDocument();
  });

  it("does not render the Instagram warning when instagram is false", () => {
    renderEditors({ hasFeaturedImage: false, metaContext: { instagram: false } });
    expect(screen.queryByText(/needs a featured image/i)).not.toBeInTheDocument();
  });

  it("gives each platform section a stable id for the publish footer links", () => {
    const { container } = renderEditors({
      metaContext: { instagram: true, facebook_page: true, threads: true },
    });
    for (const id of ["post-x", "post-linkedin", "post-instagram", "post-facebook", "post-threads"]) {
      expect(container.querySelector(`#${id}`)).not.toBeNull();
    }
  });

  it("shows Facebook section when facebook_page connected", () => {
    renderEditors({ metaContext: { facebook_page: true } });
    expect(screen.getByLabelText("Facebook post content")).toBeInTheDocument();
  });

  it("hides Facebook section when facebook_page not connected", () => {
    renderEditors({ metaContext: { facebook_page: false } });
    expect(screen.queryByLabelText("Facebook post content")).not.toBeInTheDocument();
  });

  it("shows Threads section when threads connected", () => {
    renderEditors({ metaContext: { threads: true } });
    expect(screen.getByLabelText("Threads post content")).toBeInTheDocument();
  });

  it("hides Threads section when threads not connected", () => {
    renderEditors({ metaContext: { threads: false } });
    expect(screen.queryByLabelText("Threads post content")).not.toBeInTheDocument();
  });

  it("Threads counter turns danger at >= 475 (95% of 500)", () => {
    renderEditors({ metaContext: { threads: true } });
    const textarea = screen.getByLabelText("Threads post content");
    fireEvent.change(textarea, { target: { value: "a".repeat(475) } });
    const counter = screen.getByText("475 / 500");
    expect(counter.className).toContain("text-danger");
  });

  it("LinkedIn section no longer shows Instagram or Facebook badges", () => {
    renderEditors({ metaContext: { instagram: true, facebook_page: true } });
    expect(screen.queryByLabelText("Also used as Instagram caption")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Also used as Facebook Page post")).not.toBeInTheDocument();
  });

  it("X section no longer shows Threads badge", () => {
    renderEditors({ metaContext: { threads: true } });
    // The old badge was a span with aria-label "Also posts to Threads"
    expect(screen.queryByLabelText("Also posts to Threads")).not.toBeInTheDocument();
  });

  it("save includes all five fields after editing the Instagram post text", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);

    renderEditors({
      initialXPost: "x-post",
      initialLinkedInPost: "li-post",
      metaContext: { instagram: true },
    });

    const igTextarea = screen.getByLabelText("Instagram post content");
    fireEvent.change(igTextarea, { target: { value: "ig caption updated" } });
    fireEvent.click(screen.getByRole("button", { name: /save posts/i }));

    await waitFor(() => {
      expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", {
        x_post: "x-post",
        linkedin_post: "li-post",
        instagram_caption: "ig caption updated",
        facebook_post: "",
        threads_post: "",
      });
    });
  });

  // Story 27.6: per-platform Post Format selection on the X section.

  function xFormatState(post_format: "feed" | "poll" | "thread", locked = false) {
    return {
      posts: [
        { platform: "x", post_format, available_formats: ["feed", "poll", "thread"], locked },
      ],
    };
  }

  it("hides the X textarea and shows the thread note when X format is thread with no draft yet", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("thread") as never);
    renderEditors({ initialXPost: "old feed draft" });

    expect(
      await screen.findByText("Thread content is drafted automatically.")
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("X post content")).not.toBeInTheDocument();
  });

  it("shows the poll note when X format is poll with no draft yet", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("poll") as never);
    renderEditors();

    expect(
      await screen.findByText("Poll content is drafted automatically.")
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("X post content")).not.toBeInTheDocument();
  });

  it("shows the drafting indicator when an X thread leg has an in-flight job and no content", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "x",
          post_format: "thread",
          available_formats: ["feed", "poll", "thread"],
          locked: false,
          job_id: "job-1",
          content: {},
          status: "pending",
        },
      ],
    } as never);
    renderEditors();

    expect(await screen.findByTestId("drafting-indicator")).toHaveTextContent("thread");
    expect(screen.queryByTestId("draft-preview")).not.toBeInTheDocument();
    expect(screen.queryByText("Thread content is drafted automatically.")).not.toBeInTheDocument();
  });

  it("shows the read-only preview when an X poll leg has drafted content", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "x",
          post_format: "poll",
          available_formats: ["feed", "poll", "thread"],
          locked: false,
          job_id: null,
          content: { question: "Q?", options: ["a", "b"], duration_minutes: 1440 },
          status: "pending",
        },
      ],
    } as never);
    renderEditors();

    expect(await screen.findByTestId("draft-preview")).toHaveTextContent("poll");
    expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
  });

  it("keeps the X textarea and renders the selector when the X format is Post", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("feed") as never);
    renderEditors();

    expect(await screen.findByRole("radio", { name: "Thread" })).toBeInTheDocument();
    expect(screen.getByLabelText("X post content")).toBeInTheDocument();
  });

  it("shows an error toast when changing the X format fails", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("feed") as never);
    vi.mocked(campaignsApi.setPostFormat).mockRejectedValueOnce(new Error("nope"));
    renderEditors();

    const threadRadio = await screen.findByRole("radio", { name: "Thread" });
    fireEvent.click(threadRadio);

    await waitFor(() => {
      expect(mockAddToast).toHaveBeenCalledWith("Failed to update post format.", "error");
    });
  });

  // F22: the formats query error is surfaced calmly and the feed post stays editable.
  it("surfaces a calm error state when the post-formats query fails", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockRejectedValueOnce(new Error("boom"));
    renderEditors({ initialXPost: "" });

    expect(
      await screen.findByText(/Post format options could not load/i)
    ).toBeInTheDocument();
    // The feed textarea remains available so the user is never blocked.
    expect(screen.getByLabelText("X post content")).toBeInTheDocument();
  });

  // F23: switching the X format away from feed clears the stale local feed draft
  // so it can never be re-patched to the legacy x_post column on approve.
  it("clears the local X post draft when the format switches to thread", async () => {
    vi.mocked(campaignsApi.getPostFormats)
      .mockResolvedValueOnce(xFormatState("feed") as never)
      .mockResolvedValue(xFormatState("thread") as never);
    vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: "job-x" } as never);

    const ref = createRef<SocialPostEditorsHandle>();
    render(
      withQueryClient(
        <SocialPostEditors
          campaignId="camp-1"
          initialXPost="stale feed draft"
          initialLinkedInPost=""
          readOnly={false}
          ref={ref}
        />
      )
    );

    // Edit the feed draft so local state diverges from the server value.
    const textarea = await screen.findByLabelText("X post content");
    fireEvent.change(textarea, { target: { value: "edited feed text" } });
    expect(ref.current?.getCurrentValues().x_post).toBe("edited feed text");

    // Switch to thread; the mutation resolves and the query refetches as thread.
    fireEvent.click(await screen.findByRole("radio", { name: "Thread" }));

    await waitFor(() =>
      expect(screen.queryByLabelText("X post content")).not.toBeInTheDocument()
    );
    // The stale feed draft is cleared so approve cannot re-patch it.
    expect(ref.current?.getCurrentValues().x_post).toBe("");
  });

  // Story 27.11: format-aware Approval Gate preview in read-only gate states.

  it("renders the thread preview in read-only with no selector, textarea, or job polling", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "x",
          post_format: "thread",
          available_formats: ["feed", "poll", "thread"],
          locked: false,
          job_id: null,
          content: { posts: [{ text: "first" }, { text: "second" }] },
          status: "published",
        },
      ],
    } as never);
    renderEditors({ readOnly: true, initialXPost: "" });

    expect(await screen.findByTestId("draft-preview")).toHaveTextContent("thread");
    // No format selector in read-only.
    expect(screen.queryByRole("radio", { name: "Thread" })).not.toBeInTheDocument();
    // No feed textarea for a non-feed leg.
    expect(screen.queryByLabelText("X post content")).not.toBeInTheDocument();
    // No drafting indicator (no job polling) in read-only.
    expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
  });

  it("renders the poll preview in read-only", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "x",
          post_format: "poll",
          available_formats: ["feed", "poll", "thread"],
          locked: false,
          job_id: null,
          content: { question: "Q?", options: ["a", "b"], duration_minutes: 1440 },
          status: "published",
        },
      ],
    } as never);
    renderEditors({ readOnly: true });

    expect(await screen.findByTestId("draft-preview")).toHaveTextContent("poll");
    expect(screen.queryByLabelText("X post content")).not.toBeInTheDocument();
    expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
  });

  it("does not poll a job in read-only even when the leg reports an in-flight job and no content", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "x",
          post_format: "thread",
          available_formats: ["feed", "poll", "thread"],
          locked: false,
          job_id: "job-1",
          content: {},
          status: "pending",
        },
      ],
    } as never);
    renderEditors({ readOnly: true });

    // Neutral note, never the drafting indicator or a feed textarea.
    expect(
      await screen.findByText("Thread content is drafted automatically.")
    ).toBeInTheDocument();
    expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("X post content")).not.toBeInTheDocument();
  });

  it("shows the X section in read-only when showXSection is false but a thread leg has content", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "x",
          post_format: "thread",
          available_formats: ["feed", "poll", "thread"],
          locked: false,
          job_id: null,
          content: { posts: [{ text: "only post" }] },
          status: "published",
        },
      ],
    } as never);
    // Social-only campaign with empty legacy x_post keys showXSection false.
    renderEditors({ readOnly: true, showXSection: false, initialXPost: "" });

    expect(await screen.findByTestId("draft-preview")).toHaveTextContent("thread");
    expect(within(xSection()!).getByText("X", { selector: "label" })).toBeInTheDocument();
  });

  it("shows an empty X post section while editable so its format can change (review item 8)", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("feed") as never);
    renderEditors({ readOnly: false, showXSection: false, initialXPost: "" });

    await waitFor(() => expect(xSection()).not.toBeNull());
    expect(within(xSection()!).getByText("X", { selector: "label" })).toBeInTheDocument();
    expect(screen.getByLabelText("X post content")).toHaveValue("");
  });

  it("shows an empty LinkedIn section while editable when its leg exists", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [{ platform: "linkedin", post_format: "feed", available_formats: ["feed", "video"], locked: false }],
    } as never);
    renderEditors({ readOnly: false, showLinkedInSection: false, initialLinkedInPost: "" });

    expect(await screen.findByLabelText("LinkedIn post content")).toHaveValue("");
  });

  it("keeps the X section hidden in read-only when showXSection is false and the leg is a post", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("feed") as never);
    renderEditors({ readOnly: true, showXSection: false, initialXPost: "" });

    // Allow the query to resolve, then confirm the section stays hidden.
    await waitFor(() => {
      expect(xSection()).toBeNull();
    });
    expect(screen.queryByTestId("draft-preview")).not.toBeInTheDocument();
  });

  it("renders the thread preview in editable mode alongside the selector (unchanged behavior)", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [
        {
          platform: "x",
          post_format: "thread",
          available_formats: ["feed", "poll", "thread"],
          locked: false,
          job_id: null,
          content: { posts: [{ text: "first" }] },
          status: "pending",
        },
      ],
    } as never);
    renderEditors({ readOnly: false });

    expect(await screen.findByTestId("draft-preview")).toHaveTextContent("thread");
    expect(screen.getByRole("radio", { name: "Thread" })).toBeInTheDocument();
  });

  // Story 28.2: media formats render the Media Items manager.
  describe("media formats", () => {
    function mediaStates(overrides: Record<string, string> = {}) {
      return {
        posts: [
          {
            platform: "instagram",
            post_format: overrides.instagram ?? "feed",
            available_formats: ["feed", "carousel"],
            locked: false,
            media_refs: [],
          },
          {
            platform: "linkedin",
            post_format: overrides.linkedin ?? "feed",
            available_formats: ["feed", "multi_image"],
            locked: false,
            media_refs: [],
          },
          {
            platform: "x",
            post_format: overrides.x ?? "feed",
            available_formats: ["feed", "poll", "thread", "multi_image"],
            locked: false,
            media_refs: [],
          },
          {
            platform: "threads",
            post_format: overrides.threads ?? "feed",
            available_formats: ["feed", "carousel", "video"],
            publishable_formats: ["feed", "carousel", "video"],
            locked: false,
            media_refs: [],
          },
        ],
      };
    }

    it("offers Carousel and Video for Threads (Story 29.10)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(mediaStates() as never);
      renderEditors({ metaContext: { threads: true } });
      const th = await screen.findByRole("radiogroup", { name: "Post format for Threads" });
      expect(within(th).getByRole("radio", { name: "Carousel" })).toBeInTheDocument();
      expect(within(th).getByRole("radio", { name: "Video" })).toBeInTheDocument();
      expect(screen.getByLabelText("Threads post content")).toBeInTheDocument();
    });

    it("renders the leg video picker for a Threads Video post with post text and no Feed choice (Story 29.10)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ threads: "video" }) as never);
      const { unmount } = renderEditors({ metaContext: { threads: true } });
      const picker = await screen.findByTestId("leg-video-threads");
      expect(picker).toHaveTextContent("editable");
      expect(picker).toHaveTextContent("no-feed-choice");
      expect(picker).toHaveTextContent("label:Post text");
      expect(picker.closest("[data-social-section='threads']")).not.toBeNull();
      expect(screen.queryByLabelText("Threads post content")).toBeNull();
      unmount();

      renderEditors({ readOnly: true, metaContext: { threads: true } });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-threads")).toHaveTextContent("full");
      expect(screen.queryByTestId("leg-video-threads")).toBeNull();
    });

    it("renders the media section for a Threads Carousel (Story 29.10)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ threads: "carousel" }) as never);
      renderEditors({ metaContext: { threads: true } });
      const manager = await screen.findByTestId("media-manager-threads");
      expect(manager.closest("[data-social-section='threads']")).not.toBeNull();
      expect(screen.getByTestId("media-preview-threads")).toBeInTheDocument();
      expect(screen.queryByLabelText("Threads post content")).toBeNull();
    });

    it("offers Carousel for Instagram and Multi-image for LinkedIn and X", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(mediaStates() as never);
      renderEditors({ metaContext: { instagram: true } });

      const ig = await screen.findByRole("radiogroup", { name: "Post format for instagram" });
      expect(within(ig).getByRole("radio", { name: "Carousel" })).toBeInTheDocument();
      const li = screen.getByRole("radiogroup", { name: "Post format for linkedin" });
      expect(within(li).getByRole("radio", { name: "Multi-image" })).toBeInTheDocument();
      const x = screen.getByRole("radiogroup", { name: "Post format for x" });
      expect(within(x).getByRole("radio", { name: "Multi-image" })).toBeInTheDocument();
    });

    it("disables a leg's format choice while its post is publishing, and says why", async () => {
      const states = mediaStates();
      const posts = states.posts.map((post) =>
        post.platform === "instagram"
          ? { ...post, publish_activity: { phase: "uploading", in_flight: true } }
          : post
      );
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts } as never);
      renderEditors({ metaContext: { instagram: true } });

      const ig = await screen.findByRole("radiogroup", { name: "Post format for instagram" });
      const carousel = within(ig).getByRole("radio", { name: "Carousel" });
      expect(carousel).toHaveAttribute("aria-disabled", "true");
      fireEvent.click(carousel);
      expect(campaignsApi.setPostFormat).not.toHaveBeenCalled();
      expect(screen.getByText("Format cannot change while this post is publishing.")).toBeInTheDocument();
      // Other legs stay choosable.
      const li = screen.getByRole("radiogroup", { name: "Post format for linkedin" });
      expect(within(li).getByRole("radio", { name: "Multi-image" })).not.toHaveAttribute("aria-disabled");
    });

    it("hides the Instagram post image notice until the format is known", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockReturnValueOnce(new Promise(() => {}) as never);
      renderEditors({ metaContext: { instagram: true }, hasFeaturedImage: false });
      expect(screen.getByLabelText("Instagram post content")).toBeInTheDocument();
      expect(screen.queryByText("An Instagram post needs a featured image. Add one, or pick another format.")).toBeNull();
    });

    it("still shows the Instagram post image notice when the formats request fails", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockRejectedValueOnce(new Error("boom"));
      renderEditors({ metaContext: { instagram: true }, hasFeaturedImage: false });
      expect(
        await screen.findByText("An Instagram post needs a featured image. Add one, or pick another format."),
      ).toBeInTheDocument();
    });

    it("selecting Carousel calls the format endpoint for Instagram", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates() as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: null } as never);
      renderEditors({ metaContext: { instagram: true } });

      const ig = await screen.findByRole("radiogroup", { name: "Post format for instagram" });
      fireEvent.click(within(ig).getByRole("radio", { name: "Carousel" }));
      await waitFor(() =>
        expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "instagram", "carousel")
      );
    });

    it("replaces the post text textareas with the manager for media formats", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(
        mediaStates({ instagram: "carousel", linkedin: "multi_image", x: "multi_image" }) as never
      );
      renderEditors({ metaContext: { instagram: true } });

      expect(await screen.findByTestId("media-manager-instagram")).toBeInTheDocument();
      expect(screen.getByTestId("media-manager-linkedin")).toBeInTheDocument();
      expect(screen.getByTestId("media-manager-x")).toBeInTheDocument();
      // Story 28.11: the preview sits above the editable manager, with a summary verdict.
      expect(screen.getByTestId("media-preview-instagram")).toHaveTextContent("summary");
      expect(screen.getByTestId("media-preview-linkedin")).toBeInTheDocument();
      expect(screen.getByTestId("media-preview-x")).toBeInTheDocument();
      expect(screen.queryByLabelText("Instagram post content")).not.toBeInTheDocument();
      expect(screen.queryByLabelText("LinkedIn post content")).not.toBeInTheDocument();
      expect(screen.queryByLabelText("X post content")).not.toBeInTheDocument();
      // A media format is never drafted by the thread/poll job.
      expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
    });

    // Story 28.11: read-only shows the format preview alone, with every check listed.
    it("renders the preview alone, with full checks, for a reviewer", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(
        mediaStates({ instagram: "carousel", x: "multi_image", linkedin: "multi_image" }) as never
      );
      renderEditors({ metaContext: { instagram: true }, readOnly: true });

      expect(await screen.findByTestId("media-preview-instagram")).toHaveTextContent("full");
      expect(screen.getByTestId("media-preview-x")).toBeInTheDocument();
      expect(screen.getByTestId("media-preview-linkedin")).toBeInTheDocument();
      expect(screen.queryByTestId("media-manager-instagram")).not.toBeInTheDocument();
      expect(screen.queryByTestId("media-manager-x")).not.toBeInTheDocument();
      // Inside the Epic 22 mobile tab sections.
      expect(
        document.querySelector('[data-social-section="instagram"] [data-testid="media-preview-instagram"]')
      ).not.toBeNull();
      expect(screen.queryByRole("radiogroup", { name: "Post format for instagram" })).not.toBeInTheDocument();
    });

    it("shows the X section for a media leg with no images even when showXSection is false", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(
        mediaStates({ x: "multi_image" }) as never
      );
      renderEditors({ showXSection: false });

      expect(await screen.findByTestId("media-manager-x")).toBeInTheDocument();
    });

    it("saves dirty post edits before switching a platform into a media format", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates() as never);
      vi.mocked(campaignsApi.patch).mockResolvedValueOnce({} as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: null } as never);
      renderEditors({ initialLinkedInPost: "old" });

      fireEvent.change(await screen.findByLabelText("LinkedIn post content"), {
        target: { value: "latest LinkedIn text" },
      });
      const li = screen.getByRole("radiogroup", { name: "Post format for linkedin" });
      fireEvent.click(within(li).getByRole("radio", { name: "Multi-image" }));

      await waitFor(() =>
        expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "linkedin", "multi_image")
      );
      expect(campaignsApi.patch).toHaveBeenCalledWith(
        "camp-1",
        expect.objectContaining({ linkedin_post: "latest LinkedIn text" })
      );
      const patchOrder = vi.mocked(campaignsApi.patch).mock.invocationCallOrder[0];
      const switchOrder = vi.mocked(campaignsApi.setPostFormat).mock.invocationCallOrder[0];
      expect(patchOrder).toBeLessThan(switchOrder);
    });

    it("renders the leg video picker for an Instagram Reel, editable and read-only (Story 29.4)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ instagram: "reel" }) as never);
      const { unmount } = renderEditors({ metaContext: { instagram: true } });
      expect(await screen.findByTestId("leg-video-instagram")).toHaveTextContent("editable");
      // Story 29.11: the preview gives a short verdict above the editable picker.
      const preview = screen.getByTestId("video-preview-instagram");
      expect(preview).toHaveTextContent("summary");
      expect(preview.compareDocumentPosition(screen.getByTestId("leg-video-instagram")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(preview.closest("[data-social-section='instagram']")).not.toBeNull();
      expect(screen.queryByLabelText("Instagram post content")).toBeNull();
      expect(screen.queryByTestId("media-manager-instagram")).toBeNull();
      unmount();

      renderEditors({ metaContext: { instagram: true }, readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-instagram")).toHaveTextContent("full");
      expect(screen.queryByTestId("leg-video-instagram")).toBeNull();
      expect(screen.queryByLabelText("Instagram post content")).toBeNull();
    });

    it("renders the leg video picker for an X Video post with post text and no Feed choice (Story 29.8)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ x: "video" }) as never);
      const { unmount } = renderEditors({ showXSection: false });
      const picker = await screen.findByTestId("leg-video-x");
      expect(picker).toHaveTextContent("editable");
      expect(picker).toHaveTextContent("no-feed-choice");
      expect(picker).toHaveTextContent("label:Post text");
      expect(picker.closest("[data-social-section='x']")).not.toBeNull();
      expect(screen.queryByLabelText("X post content")).toBeNull();
      expect(screen.queryByTestId("media-manager-x")).toBeNull();
      unmount();

      renderEditors({ readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-x")).toHaveTextContent("full");
      expect(screen.queryByTestId("leg-video-x")).toBeNull();
    });

    it("renders the leg video picker for a LinkedIn Video post with post text and no Feed choice (Story 29.9)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ linkedin: "video" }) as never);
      const { unmount } = renderEditors({ showLinkedInSection: false });
      const picker = await screen.findByTestId("leg-video-linkedin");
      expect(picker).toHaveTextContent("editable");
      expect(picker).toHaveTextContent("no-feed-choice");
      expect(picker).toHaveTextContent("label:Post text");
      expect(picker.closest("[data-social-section='linkedin']")).not.toBeNull();
      expect(screen.queryByLabelText("LinkedIn post content")).toBeNull();
      expect(screen.queryByTestId("media-manager-linkedin")).toBeNull();
      // Story 29.11: the preview shows the real title, so the old note is gone.
      expect(screen.queryByText("LinkedIn shows the campaign title as the video title.")).toBeNull();
      unmount();

      renderEditors({ readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-linkedin")).toHaveTextContent("full");
      expect(screen.queryByTestId("leg-video-linkedin")).toBeNull();
    });

    it("renders the Story image-or-video chooser for an Instagram Story (Story 29.5)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ instagram: "story" }) as never);
      renderEditors({ metaContext: { instagram: true } });
      const section = await screen.findByRole("group", { name: "Media for this Instagram Story" });
      expect(section.closest("[data-social-section='instagram']")).not.toBeNull();
      expect(screen.getByRole("radio", { name: "Image" })).toBeChecked();
      expect(screen.getByTestId("media-manager-instagram")).toBeInTheDocument();
      expect(screen.queryByLabelText("Instagram post content")).toBeNull();
    });

    it("saves dirty post edits before switching Instagram into a Reel", async () => {
      const states = mediaStates();
      states.posts[0].available_formats = ["feed", "carousel", "reel"];
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(states as never);
      vi.mocked(campaignsApi.patch).mockResolvedValueOnce({} as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: null } as never);
      renderEditors({ metaContext: { instagram: true }, initialInstagramCaption: "old" });

      fireEvent.change(await screen.findByLabelText("Instagram post content"), {
        target: { value: "latest caption" },
      });
      const ig = screen.getByRole("radiogroup", { name: "Post format for instagram" });
      fireEvent.click(within(ig).getByRole("radio", { name: "Reel" }));

      await waitFor(() => expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "instagram", "reel"));
      expect(campaignsApi.patch).toHaveBeenCalledWith(
        "camp-1",
        expect.objectContaining({ instagram_caption: "latest caption" })
      );
      const patchOrder = vi.mocked(campaignsApi.patch).mock.invocationCallOrder[0];
      const switchOrder = vi.mocked(campaignsApi.setPostFormat).mock.invocationCallOrder[0];
      expect(patchOrder).toBeLessThan(switchOrder);
    });

    it("does not switch format when saving the post edits fails", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates() as never);
      vi.mocked(campaignsApi.patch).mockRejectedValueOnce(new Error("nope"));
      renderEditors({ metaContext: { instagram: true } });

      fireEvent.change(await screen.findByLabelText("Instagram post content"), {
        target: { value: "edited" },
      });
      const ig = screen.getByRole("radiogroup", { name: "Post format for instagram" });
      fireEvent.click(within(ig).getByRole("radio", { name: "Carousel" }));

      await waitFor(() =>
        expect(mockAddToast).toHaveBeenCalledWith("Failed to save posts.", "error")
      );
      expect(campaignsApi.setPostFormat).not.toHaveBeenCalled();
    });

    it("shows only the preview for a locked (published) leg in an editable gate", async () => {
      const states = mediaStates({ x: "multi_image" });
      (states.posts[2] as { locked: boolean }).locked = true;
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(states as never);
      renderEditors({});

      expect(await screen.findByTestId("media-preview-x")).toHaveTextContent("full");
      expect(screen.queryByTestId("media-manager-x")).not.toBeInTheDocument();
    });

    // Story 28.7: the Facebook Page image Story.
    function facebookStates(postFormat = "feed") {
      return {
        posts: [
          {
            platform: "facebook_page",
            post_format: postFormat,
            available_formats: ["feed", "story"],
            publishable_formats: ["feed", "story"],
            locked: false,
            media_refs: [],
          },
        ],
      };
    }

    it("offers Story for Facebook and selecting it calls the format endpoint", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(facebookStates() as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: null } as never);
      renderEditors({ metaContext: { facebook_page: true } });

      const fb = await screen.findByRole("radiogroup", { name: "Post format for Facebook" });
      fireEvent.click(within(fb).getByRole("radio", { name: "Story" }));
      await waitFor(() =>
        expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "facebook_page", "story")
      );
      expect(screen.getByLabelText("Facebook post content")).toBeInTheDocument();
    });

    it("replaces the Facebook post textarea with the manager for a Story", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(facebookStates("story") as never);
      renderEditors({ metaContext: { facebook_page: true } });

      expect(await screen.findByTestId("media-manager-facebook_page")).toBeInTheDocument();
      expect(screen.queryByLabelText("Facebook post content")).not.toBeInTheDocument();
      const section = document.querySelector('[data-social-section="facebook"]');
      expect(section).not.toBeNull();
      // Story 29.7: the Facebook Story takes one image or one video through the shared chooser.
      expect(section?.querySelector('[data-story-media="facebook_page"]')).not.toBeNull();
      expect(screen.getByRole("group", { name: "Media for this Facebook Story" })).toBeInTheDocument();
    });

    it("renders the Facebook Story preview alone for a reviewer", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(facebookStates("story") as never);
      renderEditors({ metaContext: { facebook_page: true }, readOnly: true });

      expect(await screen.findByTestId("media-preview-facebook_page")).toHaveTextContent("full");
      expect(screen.queryByTestId("media-manager-facebook_page")).not.toBeInTheDocument();
      expect(screen.queryByRole("radiogroup", { name: "Post format for Facebook" })).not.toBeInTheDocument();
    });

    // Story 29.6: the Facebook Reel uses the leg video picker, without a Feed choice.
    it("offers Reel for Facebook and saves dirty post edits before switching into it", async () => {
      const states = facebookStates();
      states.posts[0].available_formats = ["feed", "story", "reel"];
      states.posts[0].publishable_formats = ["feed", "story", "reel"];
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(states as never);
      vi.mocked(campaignsApi.patch).mockResolvedValueOnce({} as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: null } as never);
      renderEditors({ metaContext: { facebook_page: true }, initialFacebookPost: "old" });

      fireEvent.change(await screen.findByLabelText("Facebook post content"), {
        target: { value: "latest Facebook text" },
      });
      const fb = screen.getByRole("radiogroup", { name: "Post format for Facebook" });
      fireEvent.click(within(fb).getByRole("radio", { name: "Reel" }));

      await waitFor(() => expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "facebook_page", "reel"));
      expect(campaignsApi.patch).toHaveBeenCalledWith(
        "camp-1",
        expect.objectContaining({ facebook_post: "latest Facebook text" })
      );
      const patchOrder = vi.mocked(campaignsApi.patch).mock.invocationCallOrder[0];
      const switchOrder = vi.mocked(campaignsApi.setPostFormat).mock.invocationCallOrder[0];
      expect(patchOrder).toBeLessThan(switchOrder);
    });

    it("renders the leg video picker for a Facebook Reel, editable and read-only", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(facebookStates("reel") as never);
      const { unmount } = renderEditors({ metaContext: { facebook_page: true } });
      const picker = await screen.findByTestId("leg-video-facebook_page");
      expect(picker).toHaveTextContent("editable");
      expect(picker).toHaveTextContent("no-feed-choice");
      expect(picker.closest("[data-social-section='facebook']")).not.toBeNull();
      expect(screen.queryByLabelText("Facebook post content")).toBeNull();
      expect(screen.queryByTestId("media-manager-facebook_page")).toBeNull();
      unmount();

      renderEditors({ metaContext: { facebook_page: true }, readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-facebook_page")).toHaveTextContent("full");
      expect(screen.queryByTestId("leg-video-facebook_page")).toBeNull();
      expect(screen.queryByLabelText("Facebook post content")).toBeNull();
    });
  });

  // Story 28.8: LinkedIn Poll drafting and preview in the LinkedIn section.
  describe("LinkedIn Poll", () => {
    function linkedinStates(postFormat = "feed", extra: Record<string, unknown> = {}) {
      return {
        posts: [
          {
            platform: "linkedin",
            post_format: postFormat,
            available_formats: ["feed", "multi_image", "poll"],
            publishable_formats: ["feed", "multi_image", "poll"],
            locked: false,
            media_refs: [],
            ...extra,
          },
        ],
      };
    }

    it("offers Poll for LinkedIn and shows the drafting indicator after selecting it", async () => {
      vi.mocked(campaignsApi.getPostFormats)
        .mockResolvedValueOnce(linkedinStates() as never)
        .mockResolvedValue(linkedinStates("poll") as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: "job-li" } as never);
      renderEditors();

      const group = await screen.findByRole("radiogroup", { name: /linkedin/i });
      fireEvent.click(within(group).getByRole("radio", { name: "Poll" }));
      await waitFor(() =>
        expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "linkedin", "poll")
      );
      expect(await screen.findByTestId("drafting-indicator")).toHaveTextContent("drafting poll");
      expect(screen.queryByLabelText("LinkedIn post content")).not.toBeInTheDocument();
    });

    it("shows the poll note when a LinkedIn poll has no draft and no job", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      renderEditors();
      const section = await waitFor(() => {
        const el = document.querySelector('[data-social-section="linkedin"]');
        expect(el).not.toBeNull();
        return el as HTMLElement;
      });
      expect(await within(section).findByText("Poll content is drafted automatically.")).toBeInTheDocument();
    });

    it("renders the LinkedIn poll preview with the LinkedIn platform, read-only too", async () => {
      const drafted = linkedinStates("poll", {
        content: { question: "Which?", options: ["a", "b"], duration_minutes: 10080 },
      });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(drafted as never);
      renderEditors({ readOnly: true, showLinkedInSection: false });

      expect(await screen.findByTestId("draft-preview")).toHaveTextContent("preview poll linkedin");
      expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
      expect(screen.queryByRole("radiogroup", { name: /linkedin/i })).not.toBeInTheDocument();
    });


    it("replaces the drafting indicator with the LinkedIn preview when the draft completes", async () => {
      const drafted = linkedinStates("poll", {
        content: { question: "Which?", options: ["a", "b"], duration_minutes: 4320 },
      });
      vi.mocked(campaignsApi.getPostFormats)
        .mockResolvedValueOnce(linkedinStates("poll", { job_id: "job-li" }) as never)
        .mockResolvedValue(drafted as never);
      renderEditors();

      const indicator = await screen.findByTestId("drafting-indicator");
      fireEvent.click(within(indicator).getByRole("button", { name: "finish draft" }));
      expect(await screen.findByTestId("draft-preview")).toHaveTextContent("preview poll linkedin");
      expect(campaignsApi.getPostFormats).toHaveBeenCalledTimes(2);
    });

    it("shows a toast and refetches when the LinkedIn draft fails", async () => {
      vi.mocked(campaignsApi.getPostFormats)
        .mockResolvedValueOnce(linkedinStates("poll", { job_id: "job-li" }) as never)
        .mockResolvedValue(linkedinStates("poll") as never);
      renderEditors();

      const indicator = await screen.findByTestId("drafting-indicator");
      fireEvent.click(within(indicator).getByRole("button", { name: "fail draft" }));
      await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Drafting failed.", "error"));
      expect(await screen.findByText("Poll content is drafted automatically.")).toBeInTheDocument();
    });

    it("shows a hidden LinkedIn section once its poll leg loads, while the post can change", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      renderEditors({ showLinkedInSection: false });
      // The leg has resolved: its format selector is on the page.
      expect(await screen.findByRole("radiogroup", { name: /linkedin/i })).toBeInTheDocument();
      expect(document.querySelector('[data-social-section="linkedin"]')).not.toBeNull();
    });

    it("keeps a hidden LinkedIn section hidden for a poll with no draft when read-only", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      const onEditableSectionsChange = vi.fn();
      renderEditors({ showLinkedInSection: false, readOnly: true, onEditableSectionsChange });
      await waitFor(() => expect(campaignsApi.getPostFormats).toHaveBeenCalled());
      // Let the resolved leg render before checking.
      await vi.mocked(campaignsApi.getPostFormats).mock.results[0].value;
      await waitFor(() => expect(onEditableSectionsChange).toHaveBeenCalled());
      expect(document.querySelector('[data-social-section="linkedin"]')).toBeNull();
      expect(onEditableSectionsChange).toHaveBeenLastCalledWith([]);
    });

    it("reports the editable post sections", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      const onEditableSectionsChange = vi.fn();
      renderEditors({ showLinkedInSection: false, onEditableSectionsChange });
      await screen.findByRole("radiogroup", { name: /linkedin/i });
      await waitFor(() => expect(onEditableSectionsChange).toHaveBeenLastCalledWith(["x", "linkedin"]));
    });
  });
});

describe("SocialPostEditors shown sections (s17)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [] } as never);
  });

  it("reports every shown section in page order, with Facebook as facebook", async () => {
    const onVisibleSectionsChange = vi.fn();
    renderEditors({
      metaContext: { instagram: true, facebook_page: true, threads: true },
      onVisibleSectionsChange,
    });
    await waitFor(() =>
      expect(onVisibleSectionsChange).toHaveBeenLastCalledWith(["x", "linkedin", "instagram", "facebook", "threads"]),
    );
    const order = [...document.querySelectorAll("[data-social-section]")].map((el) =>
      el.getAttribute("data-social-section"),
    );
    expect(order).toEqual(["x", "linkedin", "instagram", "facebook", "threads"]);
  });

  it("reports read-only sections too, and leaves out hidden ones", async () => {
    const onVisibleSectionsChange = vi.fn();
    renderEditors({
      readOnly: true,
      showXSection: false,
      metaContext: { threads: true },
      onVisibleSectionsChange,
    });
    await waitFor(() => expect(onVisibleSectionsChange).toHaveBeenLastCalledWith(["linkedin", "threads"]));
  });
  it("no longer holds the Campaign video panel; videos live in the Media tray (s18)", async () => {
    const { container } = renderEditors({ metaContext: { instagram: true } });
    await screen.findByLabelText("X post content");
    expect(container.querySelector("[data-campaign-video]")).toBeNull();
    expect(screen.queryByText("Campaign video")).toBeNull();
  });
});
