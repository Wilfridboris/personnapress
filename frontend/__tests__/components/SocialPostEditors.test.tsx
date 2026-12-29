import { describe, it, expect, vi, beforeEach } from "vitest";
import { createRef, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, fireEvent, waitFor, within, act } from "@testing-library/react";
import { SocialPostEditors, type SocialPostEditorsHandle } from "@/components/campaigns/SocialPostEditors";
import { APIError, campaignMediaApi, campaignsApi, jobsApi, publishingApi } from "@/lib/api";
import { SaveTracker, SaveTrackerProvider } from "@/lib/saveTracker";

/** The "Post text" field inside the platform's destination card. */
const getPostText = (name: string) => within(screen.getByRole("region", { name })).getByLabelText("Post text");
const queryPostText = (name: string) => {
  const card = screen.queryByRole("region", { name });
  return card ? within(card).queryByLabelText("Post text") : null;
};
const findPostText = async (name: string) =>
  within(await screen.findByRole("region", { name })).findByLabelText("Post text");

const mockRefresh = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: mockRefresh, push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    patch: vi.fn(),
    getPostFormats: vi.fn().mockResolvedValue({ posts: [] }),
    setPostFormat: vi.fn(),
    setPostInclusion: vi.fn(),
    setPostContent: vi.fn(),
    retryPublish: vi.fn(),
    confirmLive: vi.fn(),
  },
  jobsApi: { get: vi.fn() },
  campaignMediaApi: { list: vi.fn().mockResolvedValue({ items: [] }), setSelection: vi.fn() },
  campaignVideosApi: { list: vi.fn().mockResolvedValue({ items: [], upload_limits: {}, formats: [] }) },
  publishingApi: { listConnections: vi.fn().mockResolvedValue({ items: [] }) },
  APIError: class APIError extends Error {
    code: string;
    status: number;
    detail?: Record<string, unknown>;
    constructor(message: string, code = "ERR", status = 0, detail?: Record<string, unknown>) {
      super(message);
      this.code = code;
      this.status = status;
      this.detail = detail;
    }
  },
}));

const mockAddToast = vi.fn();
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({ addToast: mockAddToast, settleToasts: vi.fn() }),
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
vi.mock("@/components/campaigns/DestinationCardMedia", async () => {
  const { createContext } = await import("react");
  return {
    PostMediaSavedContext: createContext(null),
    DestinationCardMedia: ({ state, resultUnknown }: { state: { platform: string; post_format: string }; resultUnknown?: boolean }) => (
      <div data-testid={`card-media-${state.platform}`} data-result-unknown={resultUnknown}>card media {state.post_format}</div>
    ),
  };
});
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

// s22: every edit autosaves through the page's tracker; tests save at once
// by flushing it (what a blur or Approve does) instead of pressing Save posts.
let tracker = new SaveTracker();

function withQueryClient(ui: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  tracker = new SaveTracker();
  return (
    <QueryClientProvider client={client}>
      <SaveTrackerProvider tracker={tracker}>{ui}</SaveTrackerProvider>
    </QueryClientProvider>
  );
}

/** Saves every waiting edit now; true when all of them saved. */
async function savePosts(): Promise<boolean> {
  let ok = false;
  await act(async () => {
    ok = await tracker.flushAll();
  });
  return ok;
}

/** Flushes through the editors' ref, as Approve did before s22. */
async function flushRef(ref: { current: SocialPostEditorsHandle | null }): Promise<boolean> {
  let ok = false;
  await act(async () => {
    ok = (await ref.current?.flush()) ?? false;
  });
  return ok;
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
    const textarea = getPostText("X");
    fireEvent.change(textarea, { target: { value: "hello" } });
    expect(screen.getByText("5 / 280")).toBeInTheDocument();
  });

  it("X counter turns danger color when length >= 267", () => {
    renderEditors({ initialXPost: "" });
    const textarea = getPostText("X");
    const longText = "a".repeat(267);
    fireEvent.change(textarea, { target: { value: longText } });
    const counter = screen.getByText("267 / 280");
    expect(counter.className).toContain("text-danger");
  });

  it("X counter returns to graphite when below the 95% danger threshold", () => {
    // Danger begins at 95% capacity (266 chars). 265 is below, so graphite;
    // 266 is exactly at the threshold, so danger.
    renderEditors({ initialXPost: "" });
    const textarea = getPostText("X");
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
    const textarea = getPostText("LinkedIn");
    const longText = "a".repeat(2850);
    fireEvent.change(textarea, { target: { value: longText } });
    const counter = screen.getByText("2,850 / 3,000");
    expect(counter.className).toContain("text-danger");
  });

  it("has no Save posts button; an edit waits as unsaved", () => {
    renderEditors();
    expect(screen.queryByRole("button", { name: /save posts/i })).toBeNull();
    fireEvent.change(getPostText("X"), { target: { value: "new content" } });
    expect(tracker.hasUnsaved()).toBe(true);
  });

  it("saves only the fields whose text changed", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);

    renderEditors({ initialXPost: "original", initialLinkedInPost: "orig-li" });
    fireEvent.change(getPostText("X"), { target: { value: "updated x" } });

    expect(await savePosts()).toBe(true);
    expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", { x_post: "updated x" });
    expect(tracker.hasUnsaved()).toBe(false);
  });

  it("saves on its own once typing stops, without a toast", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);

    renderEditors();
    fireEvent.change(getPostText("X"), { target: { value: "x" } });
    await waitFor(() => expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", { x_post: "x" }), { timeout: 2000 });
    expect(mockAddToast).not.toHaveBeenCalled();
  });

  it("keeps a refused save at the field, marked not saved", async () => {
    vi.mocked(campaignsApi.patch).mockRejectedValue(new Error("Network error"));
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(xFormatState("feed") as never);

    renderEditors();
    await screen.findByRole("radio", { name: "Thread" });
    fireEvent.change(getPostText("X"), { target: { value: "x" } });
    expect(await savePosts()).toBe(false);
    expect(await screen.findByText("This post text was not saved. Try again.")).toBeInTheDocument();
    expect(tracker.getSummary().status).toBe("error");
    expect(getPostText("X")).toHaveValue("x");
  });

  it("reports the Campaign status a save returned", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({ status: "pending_approval" } as never);
    const onPostSaved = vi.fn();
    renderEditors({ onPostSaved });
    fireEvent.change(getPostText("LinkedIn"), { target: { value: "li" } });
    await savePosts();
    expect(onPostSaved).toHaveBeenCalledWith("linkedin", "pending_approval");
  });

  it("readOnly=true disables textareas and hides counters and save button", () => {
    renderEditors({ readOnly: true, initialXPost: "hello", initialLinkedInPost: "world" });
    const xTextarea = getPostText("X");
    const liTextarea = getPostText("LinkedIn");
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

  it("the ref flushes waiting edits and says when any are unsaved", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);
    const ref = createRef<SocialPostEditorsHandle>();
    render(
      withQueryClient(
        <SocialPostEditors campaignId="camp-1" initialXPost="init-x" initialLinkedInPost="init-li" ref={ref} />
      )
    );
    fireEvent.change(getPostText("X"), { target: { value: "new-x" } });
    expect(ref.current?.isDirty).toBe(true);
    expect(await flushRef(ref)).toBe(true);
    expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", { x_post: "new-x" });
  });

  // AC 6: Instagram section visibility driven by connection state

  it("shows Instagram section when instagram connected", () => {
    renderEditors({ metaContext: { instagram: true } });
    expect(getPostText("Instagram")).toBeInTheDocument();
  });

  it("hides Instagram section when instagram not connected", () => {
    renderEditors({ metaContext: { instagram: false } });
    expect(queryPostText("Instagram")).not.toBeInTheDocument();
  });

  it("hides Instagram section when metaContext is undefined", () => {
    renderEditors({ metaContext: undefined });
    expect(queryPostText("Instagram")).not.toBeInTheDocument();
  });

  it("shows Instagram section with empty textarea when the post text is null but instagram connected", () => {
    renderEditors({
      metaContext: { instagram: true },
      initialInstagramCaption: null,
      hasFeaturedImage: true,
    });
    const textarea = getPostText("Instagram");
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
    await screen.findByRole("radiogroup", { name: "Format for Instagram" });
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
    expect(getPostText("Facebook")).toBeInTheDocument();
  });

  it("says an empty Facebook or Threads Post publishes the fallback text, and drops the line once it has its own", () => {
    // Batch 15 browser pass: the publisher falls back to the LinkedIn (or X) text,
    // so an empty field that reads "Ready: Post." names what goes out.
    renderEditors({
      metaContext: { facebook_page: true, threads: true },
      initialLinkedInPost: "LinkedIn text",
      initialXPost: "",
    });
    const facebook = getPostText("Facebook");
    expect(facebook).toHaveAccessibleDescription(expect.stringContaining("Empty, so the LinkedIn post text is published."));
    // X has no text either, so Threads has nothing to fall back to and says nothing.
    expect(within(screen.getByRole("region", { name: "Threads" })).queryByText(/Empty, so the/)).toBeNull();

    fireEvent.change(facebook, { target: { value: "Own Facebook text" } });
    expect(within(screen.getByRole("region", { name: "Facebook" })).queryByText(/Empty, so the/)).toBeNull();

    fireEvent.change(getPostText("X"), { target: { value: "X text" } });
    expect(getPostText("Threads")).toHaveAccessibleDescription(expect.stringContaining("Empty, so the X post text is published."));
  });

  it("hides Facebook section when facebook_page not connected", () => {
    renderEditors({ metaContext: { facebook_page: false } });
    expect(queryPostText("Facebook")).not.toBeInTheDocument();
  });

  it("shows Threads section when threads connected", () => {
    renderEditors({ metaContext: { threads: true } });
    expect(getPostText("Threads")).toBeInTheDocument();
  });

  it("hides Threads section when threads not connected", () => {
    renderEditors({ metaContext: { threads: false } });
    expect(queryPostText("Threads")).not.toBeInTheDocument();
  });

  it("Threads counter turns danger at >= 475 (95% of 500)", () => {
    renderEditors({ metaContext: { threads: true } });
    const textarea = getPostText("Threads");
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

  it("save sends the edited Instagram post text", async () => {
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);

    renderEditors({
      initialXPost: "x-post",
      initialLinkedInPost: "li-post",
      metaContext: { instagram: true },
    });

    const igTextarea = getPostText("Instagram");
    fireEvent.change(igTextarea, { target: { value: "ig caption updated" } });
    await savePosts();

    expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", { instagram_caption: "ig caption updated" });
  });

  // Story 27.6: per-platform Post Format selection on the X section.

  function xFormatState(post_format: "feed" | "poll" | "thread", locked = false) {
    return {
      posts: [
        { platform: "x", post_format, available_formats: ["feed", "poll", "thread"], locked },
      ],
    };
  }

  it("replaces the X post text with one empty Thread part when the thread has no draft yet", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("thread") as never);
    renderEditors({ initialXPost: "old feed draft" });

    expect(await screen.findByLabelText("Part 1")).toHaveValue("");
    expect(queryPostText("X")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add part" })).toBeInTheDocument();
  });

  it("shows an empty question and two choices when the X poll has no draft yet", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("poll") as never);
    renderEditors();

    expect(await screen.findByLabelText("Question")).toHaveValue("");
    expect(screen.getByLabelText("Choice 1")).toBeInTheDocument();
    expect(screen.getByLabelText("Choice 2")).toBeInTheDocument();
    expect(queryPostText("X")).not.toBeInTheDocument();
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
    expect(screen.queryByLabelText("Part 1")).not.toBeInTheDocument();
  });

  it("shows the drafted X poll in editable fields", async () => {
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

    expect(await screen.findByLabelText("Question")).toHaveValue("Q?");
    expect(screen.getByLabelText("Choice 2")).toHaveValue("b");
    expect(screen.queryByTestId("draft-preview")).not.toBeInTheDocument();
    expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
  });

  it("keeps the X textarea and renders the selector when the X format is Post", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("feed") as never);
    renderEditors();

    expect(await screen.findByRole("radio", { name: "Thread" })).toBeInTheDocument();
    expect(getPostText("X")).toBeInTheDocument();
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
      await screen.findByText(/Post formats did not load/i)
    ).toBeInTheDocument();
    // The feed textarea remains available so the user is never blocked.
    expect(getPostText("X")).toBeInTheDocument();
  });

  // F23: switching the X format away from feed clears the stale local feed draft
  // so it can never be re-patched to the legacy x_post column on approve.
  it("saves the X post text before the format switches to a Thread", async () => {
    vi.mocked(campaignsApi.getPostFormats)
      .mockResolvedValueOnce(xFormatState("feed") as never)
      .mockResolvedValue(xFormatState("thread") as never);
    vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: "job-x" } as never);
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);

    renderEditors({ initialXPost: "stale feed draft" });

    fireEvent.change(await findPostText("X"), { target: { value: "edited feed text" } });
    fireEvent.click(await screen.findByRole("radio", { name: "Thread" }));

    await waitFor(() => expect(queryPostText("X")).not.toBeInTheDocument());
    expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", { x_post: "edited feed text" });
    const patchOrder = vi.mocked(campaignsApi.patch).mock.invocationCallOrder[0];
    const switchOrder = vi.mocked(campaignsApi.setPostFormat).mock.invocationCallOrder[0];
    expect(patchOrder).toBeLessThan(switchOrder);
  });

  it("keeps another platform's unsaved text when X switches to a Thread", async () => {
    const linkedin = { platform: "linkedin", post_format: "feed", available_formats: ["feed"], locked: false };
    const withLinkedIn = (format: "feed" | "thread") => ({ posts: [...xFormatState(format).posts, linkedin] });
    vi.mocked(campaignsApi.getPostFormats)
      .mockResolvedValueOnce(withLinkedIn("feed") as never)
      .mockResolvedValue(withLinkedIn("thread") as never);
    vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: "job-x" } as never);
    vi.mocked(campaignsApi.patch).mockResolvedValue({} as never);
    const ref = createRef<SocialPostEditorsHandle>();
    renderEditors({ initialXPost: "x text", initialLinkedInPost: "li text", ref });

    await screen.findByRole("radio", { name: "Thread" });
    fireEvent.change(getPostText("LinkedIn"), { target: { value: "li edited" } });
    expect(ref.current?.isDirty).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: "Thread" }));
    await waitFor(() => expect(queryPostText("X")).not.toBeInTheDocument());

    // The waiting LinkedIn edit saved before the switch.
    expect(campaignsApi.patch).toHaveBeenCalledWith("camp-1", { linkedin_post: "li edited" });
    expect(getPostText("LinkedIn")).toHaveValue("li edited");
  });

  it("asks before the page is left with unsaved post text", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(xFormatState("feed") as never);
    vi.mocked(campaignsApi.patch).mockReturnValue(new Promise(() => undefined) as never);
    renderEditors({ initialXPost: "saved" });
    await screen.findByRole("radio", { name: "Thread" });
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);

    fireEvent.change(getPostText("X"), { target: { value: "changed" } });
    const second = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(second);
    expect(second.defaultPrevented).toBe(true);
  });

  it("leaves a removed platform out of the video publishing status", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [
        { ...xFormatState("feed").posts[0], included: false, publish_activity: { phase: "uploading", in_flight: true } },
      ],
    } as never);
    renderEditors();
    await screen.findByText("Not in this Campaign.");
    expect(screen.queryByText(/sending the video/)).toBeNull();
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
    expect(queryPostText("X")).not.toBeInTheDocument();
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
    expect(queryPostText("X")).not.toBeInTheDocument();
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
    expect(await screen.findByText("No Thread is written yet.")).toBeInTheDocument();
    expect(screen.queryByTestId("drafting-indicator")).not.toBeInTheDocument();
    expect(queryPostText("X")).not.toBeInTheDocument();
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
    expect(within(xSection()!).getByRole("heading", { name: "X" })).toBeInTheDocument();
  });

  it("shows an empty X post section while editable so its format can change (review item 8)", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("feed") as never);
    renderEditors({ readOnly: false, showXSection: false, initialXPost: "" });

    await waitFor(() => expect(xSection()).not.toBeNull());
    expect(within(xSection()!).getByRole("heading", { name: "X" })).toBeInTheDocument();
    expect(getPostText("X")).toHaveValue("");
  });

  it("shows an empty LinkedIn section while editable when its leg exists", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce({
      posts: [{ platform: "linkedin", post_format: "feed", available_formats: ["feed", "video"], locked: false }],
    } as never);
    renderEditors({ readOnly: false, showLinkedInSection: false, initialLinkedInPost: "" });

    expect(await findPostText("LinkedIn")).toHaveValue("");
  });

  it("shows the X card in read-only once its leg loads, even when showXSection is false (s20)", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(xFormatState("feed") as never);
    renderEditors({ readOnly: true, showXSection: false, initialXPost: "" });

    // One card per connected platform, always: the loaded leg puts the X card on the page.
    await waitFor(() => expect(xSection()).not.toBeNull());
    expect(within(xSection()!).getByText("Format:")).toBeInTheDocument();
    expect(screen.queryByTestId("draft-preview")).not.toBeInTheDocument();
  });

  it("renders the drafted thread as editable parts alongside the selector (s21)", async () => {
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

    expect(await screen.findByLabelText("Part 1")).toHaveValue("first");
    expect(screen.queryByTestId("draft-preview")).not.toBeInTheDocument();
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
      const th = await screen.findByRole("radiogroup", { name: "Format for Threads" });
      expect(within(th).getByRole("radio", { name: "Carousel" })).toBeInTheDocument();
      expect(within(th).getByRole("radio", { name: "Video" })).toBeInTheDocument();
      expect(getPostText("Threads")).toBeInTheDocument();
    });

    it("renders the card media and post text for a Threads Video post (s21)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ threads: "video" }) as never);
      const { unmount } = renderEditors({ metaContext: { threads: true } });
      const media = await screen.findByTestId("card-media-threads");
      expect(media.closest("[data-social-section='threads']")).not.toBeNull();
      expect(document.getElementById("threads-post")).toBeNull();
      expect(document.getElementById("threads-video-caption")).not.toBeNull();
      unmount();

      renderEditors({ readOnly: true, metaContext: { threads: true } });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-threads")).toHaveTextContent("full");
      expect(screen.queryByTestId("card-media-threads")).toBeNull();
    });

    it("renders the card media for a Threads Carousel (Story 29.10, s21)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ threads: "carousel" }) as never);
      renderEditors({ metaContext: { threads: true } });
      const media = await screen.findByTestId("card-media-threads");
      expect(media.closest("[data-social-section='threads']")).not.toBeNull();
      expect(screen.queryByTestId("media-preview-threads")).toBeNull();
      expect(document.getElementById("threads-post")).toBeNull();
    });

    it("offers Carousel for Instagram and Multi-image for LinkedIn and X", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(mediaStates() as never);
      renderEditors({ metaContext: { instagram: true } });

      const ig = await screen.findByRole("radiogroup", { name: "Format for Instagram" });
      expect(within(ig).getByRole("radio", { name: "Carousel" })).toBeInTheDocument();
      const li = screen.getByRole("radiogroup", { name: "Format for LinkedIn" });
      expect(within(li).getByRole("radio", { name: "Multi-image" })).toBeInTheDocument();
      const x = screen.getByRole("radiogroup", { name: "Format for X" });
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

      const ig = await screen.findByRole("radiogroup", { name: "Format for Instagram" });
      const carousel = within(ig).getByRole("radio", { name: "Carousel" });
      expect(carousel).toHaveAttribute("aria-disabled", "true");
      fireEvent.click(carousel);
      expect(campaignsApi.setPostFormat).not.toHaveBeenCalled();
      expect(screen.getByText("Format is locked while the post is publishing.")).toBeInTheDocument();
      // Other legs stay choosable.
      const li = screen.getByRole("radiogroup", { name: "Format for LinkedIn" });
      expect(within(li).getByRole("radio", { name: "Multi-image" })).not.toHaveAttribute("aria-disabled");
    });

    it("hides the Instagram post image notice until the format is known", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockReturnValueOnce(new Promise(() => {}) as never);
      renderEditors({ metaContext: { instagram: true }, hasFeaturedImage: false });
      expect(getPostText("Instagram")).toBeInTheDocument();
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

      const ig = await screen.findByRole("radiogroup", { name: "Format for Instagram" });
      fireEvent.click(within(ig).getByRole("radio", { name: "Carousel" }));
      await waitFor(() =>
        expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "instagram", "carousel")
      );
    });

    it("replaces the feed post text with the card media for media formats", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(
        mediaStates({ instagram: "carousel", linkedin: "multi_image", x: "multi_image" }) as never
      );
      renderEditors({ metaContext: { instagram: true } });

      expect(await screen.findByTestId("card-media-instagram")).toBeInTheDocument();
      expect(screen.getByTestId("card-media-linkedin")).toBeInTheDocument();
      expect(screen.getByTestId("card-media-x")).toBeInTheDocument();
      // s21: the editable card has no preview; the preview is for a post that cannot change.
      expect(screen.queryByTestId("media-preview-instagram")).toBeNull();
      expect(document.getElementById("instagram-caption")).toBeNull();
      expect(document.getElementById("linkedin-post")).toBeNull();
      expect(document.getElementById("x-post")).toBeNull();
      // The format's own post text field takes their place.
      expect(document.getElementById("instagram-carousel-caption")).not.toBeNull();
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
      expect(screen.queryByTestId("card-media-instagram")).not.toBeInTheDocument();
      expect(screen.queryByTestId("card-media-x")).not.toBeInTheDocument();
      // Inside the Epic 22 mobile tab sections.
      expect(
        document.querySelector('[data-social-section="instagram"] [data-testid="media-preview-instagram"]')
      ).not.toBeNull();
      expect(screen.queryByRole("radiogroup", { name: "Format for Instagram" })).not.toBeInTheDocument();
    });

    it("shows the X section for a media leg with no images even when showXSection is false", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(
        mediaStates({ x: "multi_image" }) as never
      );
      renderEditors({ showXSection: false });

      expect(await screen.findByTestId("card-media-x")).toBeInTheDocument();
    });

    it("saves dirty post edits before switching a platform into a media format", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates() as never);
      vi.mocked(campaignsApi.patch).mockResolvedValueOnce({} as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: null } as never);
      renderEditors({ initialLinkedInPost: "old" });

      fireEvent.change(await findPostText("LinkedIn"), {
        target: { value: "latest LinkedIn text" },
      });
      const li = screen.getByRole("radiogroup", { name: "Format for LinkedIn" });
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

    it("renders the card media for an Instagram Reel, and the preview read-only (Story 29.4, s21)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ instagram: "reel" }) as never);
      const { unmount } = renderEditors({ metaContext: { instagram: true } });
      const media = await screen.findByTestId("card-media-instagram");
      expect(media.closest("[data-social-section='instagram']")).not.toBeNull();
      expect(screen.queryByTestId("video-preview-instagram")).toBeNull();
      expect(document.getElementById("instagram-caption")).toBeNull();
      expect(document.getElementById("instagram-reel-caption")).not.toBeNull();
      unmount();

      renderEditors({ metaContext: { instagram: true }, readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-instagram")).toHaveTextContent("full");
      expect(screen.queryByTestId("card-media-instagram")).toBeNull();
      expect(queryPostText("Instagram")).toBeNull();
    });

    it("renders the card media and post text for an X Video post (Story 29.8, s21)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ x: "video" }) as never);
      const { unmount } = renderEditors({ showXSection: false });
      const media = await screen.findByTestId("card-media-x");
      expect(media.closest("[data-social-section='x']")).not.toBeNull();
      expect(document.getElementById("x-post")).toBeNull();
      expect(document.getElementById("x-video-caption")).not.toBeNull();
      unmount();

      renderEditors({ readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-x")).toHaveTextContent("full");
      expect(screen.queryByTestId("card-media-x")).toBeNull();
    });

    it("renders the card media and post text for a LinkedIn Video post (Story 29.9, s21)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ linkedin: "video" }) as never);
      const { unmount } = renderEditors({ showLinkedInSection: false });
      const media = await screen.findByTestId("card-media-linkedin");
      expect(media.closest("[data-social-section='linkedin']")).not.toBeNull();
      expect(document.getElementById("linkedin-post")).toBeNull();
      expect(document.getElementById("linkedin-video-caption")).not.toBeNull();
      unmount();

      renderEditors({ readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-linkedin")).toHaveTextContent("full");
      expect(screen.queryByTestId("card-media-linkedin")).toBeNull();
    });

    it("renders the card media and no post text for an Instagram Story (Story 29.5, s21)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates({ instagram: "story" }) as never);
      renderEditors({ metaContext: { instagram: true } });
      const media = await screen.findByTestId("card-media-instagram");
      expect(media.closest("[data-social-section='instagram']")).not.toBeNull();
      // A Story shows no text.
      expect(queryPostText("Instagram")).toBeNull();
    });

    it("saves dirty post edits before switching Instagram into a Reel", async () => {
      const states = mediaStates();
      states.posts[0].available_formats = ["feed", "carousel", "reel"];
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(states as never);
      vi.mocked(campaignsApi.patch).mockResolvedValueOnce({} as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValueOnce({ job_id: null } as never);
      renderEditors({ metaContext: { instagram: true }, initialInstagramCaption: "old" });

      fireEvent.change(await findPostText("Instagram"), {
        target: { value: "latest caption" },
      });
      const ig = screen.getByRole("radiogroup", { name: "Format for Instagram" });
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

    it("asks before switching format when saving the post edits fails", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(mediaStates() as never);
      vi.mocked(campaignsApi.patch).mockRejectedValue(new Error("nope"));
      renderEditors({ metaContext: { instagram: true } });

      fireEvent.change(await findPostText("Instagram"), {
        target: { value: "edited" },
      });
      const ig = screen.getByRole("radiogroup", { name: "Format for Instagram" });
      fireEvent.click(within(ig).getByRole("radio", { name: "Carousel" }));

      expect(await screen.findByText("Switch format and drop the unsaved Instagram edits?")).toBeInTheDocument();
      expect(campaignsApi.setPostFormat).not.toHaveBeenCalled();
    });

    it.each([
      [{ cover_media_id: "c", trial: "manual" }, "Switching format removes the cover and the Trial Reel choice."],
      [{ cover_media_id: "c" }, "Switching format removes the cover."],
      [{ trial: "auto" }, "Switching format removes the Trial Reel choice."],
    ])("asks before a switch that removes %o (Story 36-8b)", async (choices, words) => {
      const states = mediaStates({ instagram: "reel" });
      states.posts[0].available_formats = ["feed", "reel"];
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(states as never);
      vi.mocked(campaignsApi.setPostFormat).mockResolvedValue({ job_id: null } as never);
      renderEditors({ metaContext: { instagram: true } });
      const group = await screen.findByRole("radiogroup", { name: "Format for Instagram" });
      // Chosen in another tab: the question is about the post as it is now.
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
        posts: [{ ...states.posts[0], ...choices }, ...states.posts.slice(1)],
      } as never);
      fireEvent.click(within(group).getByRole("radio", { name: "Post" }));
      expect(await screen.findByText(words)).toBeInTheDocument();
      expect(screen.getByRole("dialog", { name: "Switch the Instagram format?" })).toBeInTheDocument();
      expect(campaignsApi.setPostFormat).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "Switch format" }));
      await waitFor(() => expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "instagram", "feed"));
    });

    it("shows only the preview for a locked (published) leg in an editable gate", async () => {
      const states = mediaStates({ x: "multi_image" });
      (states.posts[2] as { locked: boolean }).locked = true;
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(states as never);
      renderEditors({});

      expect(await screen.findByTestId("media-preview-x")).toHaveTextContent("full");
      expect(screen.queryByTestId("card-media-x")).not.toBeInTheDocument();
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

      const fb = await screen.findByRole("radiogroup", { name: "Format for Facebook" });
      fireEvent.click(within(fb).getByRole("radio", { name: "Story" }));
      await waitFor(() =>
        expect(campaignsApi.setPostFormat).toHaveBeenCalledWith("camp-1", "facebook_page", "story")
      );
      expect(getPostText("Facebook")).toBeInTheDocument();
    });

    it("replaces the Facebook post text with the card media for a Story", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(facebookStates("story") as never);
      renderEditors({ metaContext: { facebook_page: true } });

      const media = await screen.findByTestId("card-media-facebook_page");
      expect(media.closest('[data-social-section="facebook"]')).not.toBeNull();
      expect(queryPostText("Facebook")).not.toBeInTheDocument();
    });

    it("renders the Facebook Story preview alone for a reviewer", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(facebookStates("story") as never);
      renderEditors({ metaContext: { facebook_page: true }, readOnly: true });

      expect(await screen.findByTestId("media-preview-facebook_page")).toHaveTextContent("full");
      expect(screen.queryByTestId("card-media-facebook_page")).not.toBeInTheDocument();
      expect(screen.queryByRole("radiogroup", { name: "Format for Facebook" })).not.toBeInTheDocument();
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

      fireEvent.change(await findPostText("Facebook"), {
        target: { value: "latest Facebook text" },
      });
      const fb = screen.getByRole("radiogroup", { name: "Format for Facebook" });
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

    it("renders the card media for a Facebook Reel, and the preview read-only", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue(facebookStates("reel") as never);
      const { unmount } = renderEditors({ metaContext: { facebook_page: true } });
      const media = await screen.findByTestId("card-media-facebook_page");
      expect(media.closest("[data-social-section='facebook']")).not.toBeNull();
      expect(document.getElementById("facebook-post")).toBeNull();
      unmount();

      renderEditors({ metaContext: { facebook_page: true }, readOnly: true });
      // Story 29.11: read-only, the playable preview stands alone with every check.
      expect(await screen.findByTestId("video-preview-facebook_page")).toHaveTextContent("full");
      expect(screen.queryByTestId("card-media-facebook_page")).toBeNull();
      expect(queryPostText("Facebook")).toBeNull();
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
      expect(queryPostText("LinkedIn")).not.toBeInTheDocument();
    });

    it("shows empty poll fields when a LinkedIn poll has no draft and no job", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      renderEditors();
      const section = await waitFor(() => {
        const el = document.querySelector('[data-social-section="linkedin"]');
        expect(el).not.toBeNull();
        return el as HTMLElement;
      });
      expect(await within(section).findByLabelText("Question")).toHaveValue("");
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


    it("replaces the drafting indicator with the drafted LinkedIn poll fields when the draft completes", async () => {
      const drafted = linkedinStates("poll", {
        content: { question: "Which?", options: ["a", "b"], duration_minutes: 4320 },
      });
      vi.mocked(campaignsApi.getPostFormats)
        .mockResolvedValueOnce(linkedinStates("poll", { job_id: "job-li" }) as never)
        .mockResolvedValue(drafted as never);
      renderEditors();

      const indicator = await screen.findByTestId("drafting-indicator");
      fireEvent.click(within(indicator).getByRole("button", { name: "finish draft" }));
      expect(await screen.findByLabelText("Question")).toHaveValue("Which?");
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
      expect(await screen.findByLabelText("Question")).toHaveValue("");
    });

    it("shows a hidden LinkedIn section once its poll leg loads, while the post can change", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      renderEditors({ showLinkedInSection: false });
      // The leg has resolved: its format selector is on the page.
      expect(await screen.findByRole("radiogroup", { name: /linkedin/i })).toBeInTheDocument();
      expect(document.querySelector('[data-social-section="linkedin"]')).not.toBeNull();
    });

    it("shows the LinkedIn card read-only for a poll with no draft, and reports nothing editable (s20)", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      const onEditableSectionsChange = vi.fn();
      renderEditors({ showLinkedInSection: false, readOnly: true, onEditableSectionsChange });
      await waitFor(() => expect(document.querySelector('[data-social-section="linkedin"]')).not.toBeNull());
      expect(screen.queryByRole("radiogroup", { name: /linkedin/i })).toBeNull();
      expect(onEditableSectionsChange).toHaveBeenLastCalledWith([]);
    });

    it("reports the editable post sections", async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValueOnce(linkedinStates("poll") as never);
      const onEditableSectionsChange = vi.fn();
      renderEditors({ showLinkedInSection: false, onEditableSectionsChange });
      await screen.findByRole("radiogroup", { name: /linkedin/i });
      // Only connected platforms have a card: this Client has LinkedIn only.
      await waitFor(() => expect(onEditableSectionsChange).toHaveBeenLastCalledWith(["linkedin"]));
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
    await findPostText("X");
    expect(container.querySelector("[data-campaign-video]")).toBeNull();
    expect(screen.queryByText("Campaign video")).toBeNull();
  });
});

// s21: Thread and Poll editing, format captions, and one "Save posts" press for everything.
describe("SocialPostEditors post text saving (s21)", () => {
  const POLL_LIMITS = { min_options: 2, max_options: 4, max_question_chars: 280, max_option_chars: 25, default_duration_minutes: 1440 };
  function xState(post_format: string, content: unknown, extra: Record<string, unknown> = {}) {
    return {
      platform: "x",
      post_format,
      available_formats: ["feed", "poll", "thread"],
      locked: false,
      job_id: null,
      content,
      status: "pending",
      format_limits: [{ post_format: "poll", poll: POLL_LIMITS }],
      ...extra,
    };
  }

  beforeEach(() => {
    vi.clearAllMocks();
    Object.defineProperty(globalThis, "CSS", {
      value: { supports: vi.fn().mockReturnValue(false) },
      writable: true,
      configurable: true,
    });
  });

  it("saves an added Thread part through the content endpoint", async () => {
    const state = xState("thread", { posts: [{ text: "first" }] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    vi.mocked(campaignsApi.setPostContent).mockResolvedValue({
      ...state,
      content: { posts: [{ text: "first" }, { text: "second" }] },
    } as never);
    const ref = createRef<SocialPostEditorsHandle>();
    render(withQueryClient(<SocialPostEditors ref={ref} campaignId="camp-1" initialXPost="" initialLinkedInPost="" />));

    await screen.findByLabelText("Part 1");
    fireEvent.click(screen.getByRole("button", { name: "Add part" }));
    fireEvent.change(screen.getByLabelText("Part 2"), { target: { value: "second" } });
    expect(ref.current?.isDirty).toBe(true);
    expect(await savePosts()).toBe(true);

    expect(campaignsApi.setPostContent).toHaveBeenCalledWith("camp-1", "x", {
      posts: [{ text: "first" }, { text: "second" }],
    });
    // Only format text changed: the Campaign texts are not patched.
    expect(campaignsApi.patch).not.toHaveBeenCalled();
    expect(mockAddToast).not.toHaveBeenCalled();
  });

  it("shows the 422 messages at the Thread fields and keeps the edit", async () => {
    const state = xState("thread", { posts: [{ text: "first" }] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    vi.mocked(campaignsApi.setPostContent).mockRejectedValue(
      new APIError("Part 2 needs text.", "POST_CONTENT_INVALID", 422, { messages: ["Part 2 needs text."] }),
    );
    renderEditors();

    await screen.findByLabelText("Part 1");
    fireEvent.click(screen.getByRole("button", { name: "Add part" }));
    expect(await savePosts()).toBe(false);

    expect(await screen.findByText("Part 2 needs text.")).toBeInTheDocument();
    expect(screen.getByLabelText("Part 2")).toHaveAttribute("aria-invalid", "true");
    expect(tracker.getSummary().status).toBe("error");
  });

  it("saves Poll choices with the saved duration and disables Add choice at the limit", async () => {
    const state = xState("poll", { question: "Q?", options: ["a", "b", "c"], duration_minutes: 1440 });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    vi.mocked(campaignsApi.setPostContent).mockResolvedValue(state as never);
    renderEditors();

    await screen.findByLabelText("Choice 3");
    fireEvent.click(screen.getByRole("button", { name: "Add choice" }));
    fireEvent.change(screen.getByLabelText("Choice 4"), { target: { value: "d" } });
    const add = screen.getByRole("button", { name: "Add choice" });
    expect(add).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("A poll holds up to 4 choices.")).toBeInTheDocument();
    fireEvent.click(add);
    expect(screen.queryByLabelText("Choice 5")).toBeNull();

    await savePosts();
    await waitFor(() =>
      expect(campaignsApi.setPostContent).toHaveBeenCalledWith("camp-1", "x", {
        question: "Q?",
        options: ["a", "b", "c", "d"],
        duration_minutes: 1440,
      }),
    );
  });

  it("saves a changed Reel caption through the media endpoint, keeping the video", async () => {
    const reel = {
      platform: "instagram",
      post_format: "reel",
      available_formats: ["feed", "reel"],
      locked: false,
      media_refs: ["vid-1"],
      content: { caption: "old", share_to_feed: true },
    };
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [reel] } as never);
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(reel as never);
    const ref = createRef<SocialPostEditorsHandle>();
    render(
      withQueryClient(
        <SocialPostEditors ref={ref} campaignId="camp-1" initialXPost="" initialLinkedInPost="" metaContext={{ instagram: true }} />,
      ),
    );

    await screen.findByTestId("card-media-instagram");
    const caption = getPostText("Instagram");
    expect(caption).toHaveValue("old");
    fireEvent.change(caption, { target: { value: "new caption" } });
    // Approve (or a blur) saves pending format edits.
    expect(await flushRef(ref)).toBe(true);
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [{ media_item_id: "vid-1" }],
      caption: "new caption",
    });
  });

  it("shows the ready line at the card foot, from the backend validation", async () => {
    const state = xState("thread", { posts: [{ text: "a" }] }, {
      validation: { valid: false, messages: ["Part 1 is too short.", "Add a second part."] },
    });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    renderEditors();
    const line = await screen.findByText("Not ready: part 1 is too short; add a second part.");
    expect(line.closest("[role=status]")).not.toBeNull();
    expect(screen.queryByText(/things to fix before this can publish/)).toBeNull();
  });

  it("says Ready with the post's shape when the backend has nothing to fix", async () => {
    const state = xState("thread", { posts: [{ text: "a" }, { text: "b" }] }, { validation: { valid: true, messages: [] } });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    renderEditors();
    expect(await screen.findByText(/^Ready: Thread/)).toBeInTheDocument();
  });

  it("saves a new Poll with the platform's default duration", async () => {
    const state = xState("poll", { question: "Q?", options: ["a", "b"] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    vi.mocked(campaignsApi.setPostContent).mockResolvedValue(state as never);
    renderEditors();
    fireEvent.change(await screen.findByLabelText("Choice 2"), { target: { value: "bb" } });
    await savePosts();
    await waitFor(() =>
      expect(campaignsApi.setPostContent).toHaveBeenCalledWith("camp-1", "x", {
        question: "Q?",
        options: ["a", "bb"],
        duration_minutes: 1440,
      }),
    );
  });

  it("keeps text typed while a save runs", async () => {
    const state = xState("thread", { posts: [{ text: "first" }] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    let finish: (value: unknown) => void = () => undefined;
    vi.mocked(campaignsApi.setPostContent).mockReturnValue(new Promise((resolve) => (finish = resolve)) as never);
    const ref = createRef<SocialPostEditorsHandle>();
    renderEditors({ ref });

    fireEvent.change(await screen.findByLabelText("Part 1"), { target: { value: "first a" } });
    let flushed: Promise<boolean> = Promise.resolve(true);
    act(() => {
      flushed = tracker.flushAll();
    });
    await waitFor(() => expect(campaignsApi.setPostContent).toHaveBeenCalled());
    fireEvent.change(screen.getByLabelText("Part 1"), { target: { value: "first ab" } });
    await act(async () => {
      finish({ ...state, content: { posts: [{ text: "first a" }] } });
      await flushed;
    });

    expect(screen.getByLabelText("Part 1")).toHaveValue("first ab");
    expect(ref.current?.isDirty).toBe(true);
  });

  it("saves a caption with the media order from the cache, not the order on screen", async () => {
    const carousel = {
      platform: "instagram",
      post_format: "carousel",
      available_formats: ["feed", "carousel"],
      locked: false,
      media_refs: ["m1", "m2"],
      content: { caption: "old", slides: [{ caption: "" }, { caption: "" }] },
    };
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [carousel] } as never);
    vi.mocked(campaignMediaApi.setSelection).mockResolvedValue(carousel as never);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    const ref = createRef<SocialPostEditorsHandle>();
    render(
      <QueryClientProvider client={client}>
        <SocialPostEditors ref={ref} campaignId="camp-1" initialXPost="" initialLinkedInPost="" metaContext={{ instagram: true }} />
      </QueryClientProvider>,
    );
    fireEvent.change(await findPostText("Instagram"), { target: { value: "new caption" } });
    // A Move saved elsewhere lands in the cache before the caption is sent.
    client.setQueryData(["campaign-post-formats", "camp-1"], { posts: [{ ...carousel, media_refs: ["m2", "m1"] }] });
    expect(await flushRef(ref)).toBe(true);
    expect(campaignMediaApi.setSelection).toHaveBeenCalledWith("camp-1", "instagram", {
      items: [{ media_item_id: "m2" }, { media_item_id: "m1" }],
      caption: "new caption",
    });
  });

  it("disables Add part at the Thread part cap, with the reason", async () => {
    const state = xState("thread", { posts: [{ text: "a" }, { text: "b" }] }, {
      format_limits: [{ post_format: "thread", max_parts: 2 }],
    });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    renderEditors();
    await screen.findByLabelText("Part 2");
    expect(screen.getByRole("button", { name: "Add part" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("A Thread holds up to 2 parts.")).toBeInTheDocument();
  });

  it("moves each error with its part, and focus to the next part, when a part is removed", async () => {
    const state = xState("thread", { posts: [{ text: "a" }, { text: "b" }, { text: "c" }] });
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [state] } as never);
    vi.mocked(campaignsApi.setPostContent).mockRejectedValue(
      new APIError("Part 3 is too long.", "POST_CONTENT_INVALID", 422, { messages: ["Part 3 is too long."] }),
    );
    renderEditors();
    fireEvent.change(await screen.findByLabelText("Part 3"), { target: { value: "c long" } });
    await savePosts();
    expect(await screen.findByText("Part 3 is too long.")).toBeInTheDocument();

    const third = screen.getByLabelText("Part 3");
    fireEvent.click(screen.getByRole("button", { name: "Remove part 1" }));
    // The old part 3 is now part 2 and keeps its message and its field id.
    const moved = screen.getByLabelText("Part 2");
    expect(moved).toBe(third);
    expect(moved).toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByLabelText("Part 3")).toBeNull();
    await waitFor(() => expect(screen.getByLabelText("Part 1")).toHaveFocus());
  });
});

describe("SocialPostEditors: publish states on the cards (s23)", () => {
  function linkedIn(extra: Record<string, unknown> = {}) {
    return {
      platform: "linkedin",
      post_format: "feed",
      available_formats: ["feed"],
      publishable_formats: ["feed"],
      locked: false,
      job_id: null,
      status: "pending",
      validation: { valid: true, messages: [] },
      ...extra,
    };
  }
  const failedJob = { id: "job-1", attempt_count: 1, status: "failed", error_details: '{"linkedin":"x"}' };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("reads Published with the time and View live, and the post is read-only", async () => {
    const at = new Date(2026, 5, 18, 9, 2).toISOString().replace(/\.\d{3}Z$/, "");
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [linkedIn({ status: "published", locked: true, published_at: at, permalink: "https://lnkd.in/p" })],
    } as never);
    renderEditors({ initialLinkedInPost: "Hello" });
    const card = await screen.findByRole("region", { name: "LinkedIn" });
    const line = await within(card).findByText("Published Thu 18 Jun 2026, 9:02 AM.");
    expect(line.closest("[role=status]")).not.toBeNull();
    expect(within(card).getByRole("link", { name: /View live on LinkedIn/ })).toHaveAttribute("href", "https://lnkd.in/p");
    expect(within(card).getByLabelText("Post text")).toBeDisabled();
  });

  it("reads Publishing to LinkedIn while the post is sent, and locks the post", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [linkedIn({ publish_activity: { phase: "uploading", in_flight: true } })],
    } as never);
    renderEditors({ initialLinkedInPost: "Hello" });
    const card = await screen.findByRole("region", { name: "LinkedIn" });
    expect(await within(card).findByText("Publishing to LinkedIn")).toBeInTheDocument();
    expect(within(card).getByLabelText("Post text")).toBeDisabled();
  });

  it("shows a failed post's reason, Retry LinkedIn and the attempt at the top of its card, and retries it", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [linkedIn({ status: "failed", publish_error: "LinkedIn refused the post. Reconnect LinkedIn, then retry." })],
    } as never);
    vi.mocked(campaignsApi.retryPublish).mockResolvedValue({ job_id: "job-2" } as never);
    vi.mocked(jobsApi.get).mockResolvedValue({ status: "complete" } as never);
    const onRetrySettled = vi.fn();
    renderEditors({
      initialLinkedInPost: "Hello",
      campaignStatus: { key: "partly_published" },
      publishJob: failedJob,
      onRetrySettled,
    });
    const card = await screen.findByRole("region", { name: "LinkedIn" });
    expect(await within(card).findByText("LinkedIn refused the post. Reconnect LinkedIn, then retry.")).toBeInTheDocument();
    expect(within(card).getByText("Attempt 1 of 3")).toBeInTheDocument();
    // A failed post stays editable (s24).
    expect(within(card).getByLabelText("Post text")).not.toBeDisabled();
    fireEvent.click(within(card).getByRole("button", { name: "Retry LinkedIn" }));
    await waitFor(() => expect(campaignsApi.retryPublish).toHaveBeenCalledWith("camp-1", "linkedin"));
    expect(await within(card).findByText("Publishing to LinkedIn")).toBeInTheDocument();
    await waitFor(() => expect(onRetrySettled).toHaveBeenCalled(), { timeout: 6000 });
  }, 10000);

  it("offers Post again anyway on a published Campaign when nobody knows whether the post is live", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [linkedIn({ status: "failed", publish_error: "It may already be live." })],
    } as never);
    vi.mocked(campaignsApi.retryPublish).mockRejectedValue(new Error("stop here"));
    renderEditors({
      initialLinkedInPost: "Hello",
      campaignStatus: { key: "published" },
      publishJob: failedJob,
      unknownResultPlatforms: ["linkedin"],
    });
    const card = await screen.findByRole("region", { name: "LinkedIn" });
    fireEvent.click(await within(card).findByRole("button", { name: /Post again anyway/ }));
    await waitFor(() =>
      expect(campaignsApi.retryPublish).toHaveBeenCalledWith("camp-1", "linkedin", { postAgainAnyway: true }),
    );
  });

  it("offers no other format and no other media while nobody knows whether the post is live (Story 36-9)", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [
        linkedIn({
          status: "failed",
          post_format: "video",
          available_formats: ["feed", "video"],
          publishable_formats: ["feed", "video"],
          media_refs: ["v1"],
        }),
      ],
    } as never);
    renderEditors({
      initialLinkedInPost: "Hello",
      campaignStatus: { key: "failed" },
      publishJob: failedJob,
      unknownResultPlatforms: ["linkedin"],
    });
    const card = await screen.findByRole("region", { name: "LinkedIn" });
    expect(await within(card).findByRole("radio", { name: "Post" })).toHaveAttribute("aria-disabled", "true");
    expect(within(card).getByText(/Its format can change once you have answered above/)).toBeInTheDocument();
    // What the media section then hides has its own test (DestinationCardMedia.test.tsx).
    expect(within(card).getByTestId("card-media-linkedin")).toHaveAttribute("data-result-unknown", "true");
  });

  it("shows the reason without Retry where the Campaign takes none", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [linkedIn({ publish_error: "The post text was over the LinkedIn limit. Shorten it, then retry LinkedIn." })],
    } as never);
    renderEditors({ initialLinkedInPost: "Hello", campaignStatus: { key: "approved" }, publishJob: failedJob });
    const card = await screen.findByRole("region", { name: "LinkedIn" });
    expect(await within(card).findByText(/over the LinkedIn limit/)).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: /Retry/ })).toBeNull();
  });
});

describe("SocialPostEditors: posts with times of their own (36-6b)", () => {
  const at = (day: number) => new Date(2099, 0, day, 9, 0).toISOString().replace("Z", "");
  const post = (platform: string, extra: Record<string, unknown> = {}) => ({
    platform,
    post_format: "feed",
    available_formats: ["feed"],
    publishable_formats: ["feed"],
    locked: false,
    job_id: null,
    status: "pending",
    validation: { valid: true, messages: [] },
    ...extra,
  });
  const card = (name: string) => screen.findByRole("region", { name });
  const waitingJob = { id: "job-2", attempt_count: 0, status: "scheduled", error_details: null };

  function show(posts: unknown[], props: Partial<React.ComponentProps<typeof SocialPostEditors>> = {}) {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts } as never);
    return renderEditors({
      initialXPost: "Hi",
      initialLinkedInPost: "Hello",
      campaignStatus: { key: "scheduled" },
      publishJob: waitingJob,
      ...props,
    });
  }

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [] } as never);
  });

  it("shows on each card its own time, and Approved without one", async () => {
    show([post("x"), post("linkedin"), post("threads")], {
      initialThreadsPost: "Hey",
      scheduleRuns: [
        { scheduled_at: at(5), platforms: ["x"] },
        { scheduled_at: at(6), platforms: ["linkedin"] },
      ],
    });
    expect(await card("X")).toHaveTextContent("Mon 5 Jan 2099, 9:00 AM");
    expect(await card("LinkedIn")).toHaveTextContent("Tue 6 Jan 2099, 9:00 AM");
    const threads = await card("Threads");
    expect(threads).toHaveTextContent("Approved");
    expect(threads).not.toHaveTextContent("Scheduled");
  });

  it("offers Retry on a failed post while the others wait, and none on a post that got a new time", async () => {
    const failed = post("linkedin", { status: "failed", publish_error: "LinkedIn refused the post." });
    const view = show([post("x"), failed], {
      failedPlatforms: ["linkedin"],
      scheduleRuns: [{ scheduled_at: at(5), platforms: ["x"] }],
    });
    const li = await card("LinkedIn");
    fireEvent.click(await within(li).findByRole("button", { name: "Retry LinkedIn" }));
    await waitFor(() => expect(campaignsApi.retryPublish).toHaveBeenCalled());
    expect(vi.mocked(campaignsApi.retryPublish).mock.calls[0].slice(0, 2)).toEqual(["camp-1", "linkedin"]);
    expect(within(await card("X")).queryByRole("button", { name: /^Retry/ })).toBeNull();
    view.unmount();

    show([post("x"), failed], {
      failedPlatforms: ["linkedin"],
      scheduleRuns: [{ scheduled_at: at(5), platforms: ["x", "linkedin"] }],
    });
    const again = await card("LinkedIn");
    await waitFor(() => expect(again).toHaveTextContent("Mon 5 Jan 2099, 9:00 AM"));
    expect(within(again).queryByRole("button", { name: /^Retry/ })).toBeNull();
    expect(within(again).queryByText("LinkedIn refused the post.")).toBeNull();
  });

  it.each([
    ["scheduled", [{ scheduled_at: at(5), platforms: ["linkedin"] }], []],
    ["publishing", [], ["linkedin"]],
    ["approved", [], []],
  ])("reads Failed, not Approved, on a post that failed: Campaign %s", async (key, scheduleRuns, publishingPlatforms) => {
    show([post("x", { publish_error: "X returned 500." }), post("linkedin")], {
      campaignStatus: { key },
      failedPlatforms: ["x"],
      scheduleRuns,
      publishingPlatforms,
    });
    const badge = async (name: string) => (await card(name)).querySelector("[data-family]");
    await waitFor(async () => expect(await badge("X")).toHaveTextContent("Failed"));
    expect(await badge("LinkedIn")).not.toHaveTextContent("Failed");
  });

  it("lets a post that may be live be posted again while only the others wait", async () => {
    show([post("x"), post("linkedin", { status: "failed" })], {
      unknownResultPlatforms: ["linkedin"],
      scheduleRuns: [{ scheduled_at: at(5), platforms: ["x"] }],
    });
    const li = await card("LinkedIn");
    expect(await within(li).findByRole("button", { name: /^Post again anyway/ })).toBeInTheDocument();
    expect(li).toHaveTextContent(
      "PersonPress does not know if this post went out to LinkedIn, so it may already be live.",
    );
  });

  it("lets it be posted again when only the Blog waits, and holds it when nobody knows what waits", async () => {
    const lost = { unknownResultPlatforms: ["linkedin"], campaignStatus: { key: "scheduled" } };
    const posts = [post("x"), post("linkedin", { status: "failed" })];
    const view = show(posts, { ...lost, scheduleRuns: [] });
    expect(
      await within(await card("LinkedIn")).findByRole("button", { name: /^Post again anyway/ }),
    ).toBeInTheDocument();
    view.unmount();

    show(posts, { ...lost, scheduleRuns: [{ scheduled_at: at(5), platforms: null }] });
    const li = await card("LinkedIn");
    expect(await within(li).findByRole("button", { name: /^It is live/ })).toBeInTheDocument();
    expect(within(li).queryByRole("button", { name: /^Post again anyway/ })).toBeNull();
  });
});

describe("SocialPostEditors: a post whose result nobody knows", () => {
  const SERVER_TEXT =
    "PersonPress sent this post to LinkedIn but did not get an answer, so it may already be live. " +
    "Check your LinkedIn account. If the post is there, choose It is live. If it is not, choose Post again anyway.";
  function post(platform: string, extra: Record<string, unknown> = {}) {
    return {
      platform,
      post_format: "feed",
      available_formats: ["feed"],
      publishable_formats: ["feed"],
      locked: false,
      job_id: null,
      status: "failed",
      validation: { valid: true, messages: [] },
      ...extra,
    };
  }
  const job = { id: "job-1", attempt_count: 1, status: "failed", error_details: '{"linkedin":"outcome_unknown"}' };
  const card = (name: string) => screen.findByRole("region", { name });
  const live = (el: HTMLElement) => within(el).findByRole("button", { name: /^It is live/ });
  const again = (el: HTMLElement) => within(el).queryByRole("button", { name: /^Post again anyway/ });

  function show(posts: unknown[], props: Partial<React.ComponentProps<typeof SocialPostEditors>> = {}) {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts } as never);
    return renderEditors({
      initialLinkedInPost: "Hello",
      campaignStatus: { key: "partly_published" },
      publishJob: job,
      unknownResultPlatforms: ["linkedin"],
      ...props,
    });
  }

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [] } as never);
  });

  it("asks the question with It is live first, then Post again anyway and its risk", async () => {
    show([post("linkedin", { publish_error: SERVER_TEXT })]);
    const el = await card("LinkedIn");
    const first = await live(el);
    expect(within(el).getByText("Is this post live on LinkedIn?")).toBeInTheDocument();
    expect(within(el).getByText(SERVER_TEXT)).toBeInTheDocument();
    expect(first.compareDocumentPosition(again(el)!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(el).getByText("Posting again can create a second post.")).toBeInTheDocument();
    expect(within(el).queryByRole("button", { name: /^Retry/ })).toBeNull();
    // Never "Ready" under a post that may be out already.
    expect(within(el).queryByText(/^Ready/)).toBeNull();
  });

  it("marks the post as live: Published, said once, the page refreshed and the focus on the card", async () => {
    const onRetrySettled = vi.fn();
    vi.mocked(campaignsApi.confirmLive).mockImplementation(async () => {
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
        posts: [post("linkedin", { status: "published", locked: true })],
      } as never);
      return { platform: "linkedin", result: "success", campaign_status: "published" };
    });
    show([post("linkedin", { publish_error: SERVER_TEXT })], { onRetrySettled });
    const el = await card("LinkedIn");
    const button = await live(el);
    button.focus();
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(within(el).queryByRole("button", { name: /^It is live/ })).toBeNull());
    expect(campaignsApi.confirmLive).toHaveBeenCalledTimes(1);
    expect(campaignsApi.confirmLive).toHaveBeenCalledWith("camp-1", "linkedin");
    expect(campaignsApi.retryPublish).not.toHaveBeenCalled();
    expect(mockAddToast).toHaveBeenCalledTimes(1);
    expect(mockAddToast).toHaveBeenCalledWith(
      "The LinkedIn post is marked as live. This Campaign is published.",
      "success",
      { about: ["camp-1:linkedin"] },
    );
    expect(within(el).getAllByText(/^Published/).length).toBeGreaterThan(0);
    expect(onRetrySettled).toHaveBeenCalledTimes(1);
    expect(within(el).getByRole("heading", { name: "LinkedIn" })).toHaveFocus();
  });

  it("does not call the Campaign published when other posts did not go out", async () => {
    vi.mocked(campaignsApi.confirmLive).mockResolvedValue({
      platform: "linkedin", result: "success", campaign_status: "partially_published",
    });
    show([post("linkedin")]);
    fireEvent.click(await live(await card("LinkedIn")));
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("The LinkedIn post is marked as live.", "success", { about: ["camp-1:linkedin"] }));
  });

  it.each([
    [409, "PUBLISH_IN_PROGRESS", "This campaign is still being published. Refresh in a few minutes to see the result.", true],
    [409, "RESULT_NOT_UNKNOWN", "There is nothing to confirm for LinkedIn. Refresh the page to see its result.", true],
    [404, "NOT_FOUND", "Campaign not found.", false],
  ])("shows the server's sentence on %i %s", async (status, code, message, refreshes) => {
    vi.mocked(campaignsApi.confirmLive).mockRejectedValue(new APIError(message, code, status));
    const onRetrySettled = vi.fn();
    show([post("linkedin")], { onRetrySettled });
    const el = await card("LinkedIn");
    fireEvent.click(await live(el));
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(message, "error", { about: ["camp-1:linkedin"] }));
    expect(onRetrySettled).toHaveBeenCalledTimes(refreshes ? 1 : 0);
    // The answer was not saved, so the question stays until the page says otherwise.
    expect(await live(el)).toBeInTheDocument();
  });

  it("offers only It is live on a platform removed from the Campaign", async () => {
    show([post("linkedin", { included: false })]);
    const el = await card("LinkedIn");
    expect(await live(el)).toBeInTheDocument();
    expect(again(el)).toBeNull();
    expect(within(el).getByText(/If it is not, you can leave this as it is\.$/)).toBeInTheDocument();
    expect(within(el).queryByText(/Post again/)).toBeNull();
    expect(within(el).getByText("Not in this Campaign.")).toBeInTheDocument();
  });

  it("shows no failure on a removed platform whose result is known", async () => {
    show([post("linkedin", { included: false, publish_error: "LinkedIn refused the post." })], {
      unknownResultPlatforms: [],
    });
    const el = await card("LinkedIn");
    expect(await within(el).findByText("Not in this Campaign.")).toBeInTheDocument();
    expect(within(el).queryByText("LinkedIn refused the post.")).toBeNull();
  });

  it("asks also when the unknown result is on an older publish", async () => {
    show([post("linkedin", { status: "pending" })], {
      campaignStatus: { key: "published" },
      publishJob: { ...job, status: "complete", error_details: '{"x":"success"}' },
    });
    const el = await card("LinkedIn");
    expect(await live(el)).toBeInTheDocument();
    fireEvent.click(again(el)!);
    await waitFor(() =>
      expect(campaignsApi.retryPublish).toHaveBeenCalledWith("camp-1", "linkedin", { postAgainAnyway: true }),
    );
  });

  it("asks nothing while the server sends no list, whatever the newest job says", async () => {
    show([post("linkedin", { publish_error: SERVER_TEXT })], { unknownResultPlatforms: undefined });
    const el = await card("LinkedIn");
    expect(await within(el).findByText(SERVER_TEXT)).toBeInTheDocument();
    expect(within(el).queryByRole("button", { name: /^It is live/ })).toBeNull();
  });

  it("keeps It is live after the third retry, and says why there is no other one", async () => {
    show([post("linkedin")], { publishJob: { ...job, attempt_count: 3 } });
    const el = await card("LinkedIn");
    expect(await live(el)).toBeInTheDocument();
    expect(again(el)).toBeNull();
    expect(within(el).getByText("No retries are left, so it cannot be posted again from here.")).toBeInTheDocument();
    // The text does not send the customer to a button that is not there.
    expect(el).toHaveTextContent(/If the post is there, choose It is live\./);
    expect(el).not.toHaveTextContent("Post again anyway");
  });

  it.each([
    ["needs_review", "To post it again, approve this Campaign first."],
    ["scheduled", "To post it again, unschedule this Campaign first."],
  ])("says how to post again while the Campaign is %s", async (key, note) => {
    show([post("linkedin")], { campaignStatus: { key } });
    const el = await card("LinkedIn");
    expect(await live(el)).toBeInTheDocument();
    expect(again(el)).toBeNull();
    expect(within(el).getByText(note)).toBeInTheDocument();
  });

  it("answers one of several unknown posts and leaves the other", async () => {
    vi.mocked(campaignsApi.confirmLive).mockResolvedValue({
      platform: "x", result: "success", campaign_status: "partially_published",
    });
    show([post("linkedin"), post("x")], { initialXPost: "Hi", unknownResultPlatforms: ["linkedin", "x"] });
    const x = await card("X");
    fireEvent.click(await live(x));
    await waitFor(() => expect(within(x).queryByRole("button", { name: /^It is live/ })).toBeNull());
    expect(campaignsApi.confirmLive).toHaveBeenCalledWith("camp-1", "x");
    expect(await live(await card("LinkedIn"))).toBeInTheDocument();
  });

  it("links to the account only where its address is known", async () => {
    vi.mocked(publishingApi.listConnections).mockResolvedValue({
      items: [
        { platform: "x", connected: true, account_identifier: "@acme" },
        { platform: "linkedin", connected: true, account_identifier: "Acme Studio" },
      ],
    } as never);
    show([post("linkedin"), post("x")], {
      initialXPost: "Hi", clientId: "client-1", unknownResultPlatforms: ["linkedin", "x"],
    });
    const link = await within(await card("X")).findByRole("link", { name: /Open @acme on X/ });
    expect(link).toHaveAttribute("href", "https://x.com/acme");
    expect(link).toHaveAttribute("target", "_blank");
    expect(within(await card("LinkedIn")).queryByRole("link", { name: /^Open/ })).toBeNull();
  });

  // A plain X Post has no state of its own: only the Campaign knows it is out.
  it("X live, LinkedIn failed: X reads Published with no Remove and no Retry, LinkedIn keeps both", async () => {
    show([post("x", { status: "pending" }), post("linkedin", { publish_error: "LinkedIn refused the post." })], {
      initialXPost: "Hi",
      publishedPlatforms: ["x"],
      unknownResultPlatforms: [],
    });
    const x = await card("X");
    expect((await within(x).findAllByText(/^Published/)).length).toBeGreaterThan(0);
    expect(within(x).queryByText("Failed")).toBeNull();
    expect(within(x).queryByRole("button", { name: /Options for the X post|^Retry/ })).toBeNull();
    expect(within(x).getByLabelText("Post text")).toBeDisabled();
    const li = await card("LinkedIn");
    expect(within(li).getByText("Failed")).toBeInTheDocument();
    expect(within(li).getByRole("button", { name: "Retry LinkedIn" })).toBeInTheDocument();
    expect(within(li).getByRole("button", { name: "Options for the LinkedIn post" })).toBeInTheDocument();
  });

  it("X unknown, LinkedIn live: X asks and never reads Failed, LinkedIn reads Published", async () => {
    show([post("x", { status: "pending" }), post("linkedin", { status: "pending" })], {
      initialXPost: "Hi",
      publishedPlatforms: ["linkedin"],
      unknownResultPlatforms: ["x"],
    });
    const x = await card("X");
    expect(await live(x)).toBeInTheDocument();
    expect(again(x)).toBeInTheDocument();
    expect(within(x).getByText("May be live")).toBeInTheDocument();
    expect(within(x).queryByText("Failed")).toBeNull();
    // Removing a post nobody knows about is allowed.
    expect(within(x).getByRole("button", { name: "Options for the X post" })).toBeInTheDocument();
    const li = await card("LinkedIn");
    expect(within(li).getAllByText(/^Published/).length).toBeGreaterThan(0);
    expect(within(li).queryByRole("button", { name: /It is live|Options for/ })).toBeNull();
  });

  it("asks with both choices again after the platform was removed and added back", async () => {
    const setInclusion = vi.mocked(campaignsApi.setPostInclusion);
    setInclusion.mockImplementation(async (_id, _platform, included) => {
      const next = post("linkedin", { included });
      vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({ posts: [next] } as never);
      return next as never;
    });
    show([post("linkedin")]);
    const el = await card("LinkedIn");
    await live(el);
    fireEvent.click(within(el).getByRole("button", { name: "Options for the LinkedIn post" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Remove from Campaign" }));
    expect(await within(el).findByText("Not in this Campaign.")).toBeInTheDocument();
    expect(await live(el)).toBeInTheDocument();
    expect(again(el)).toBeNull();
    fireEvent.click(await within(el).findByRole("button", { name: "Add LinkedIn" }));
    await waitFor(() => expect(again(el)).toBeInTheDocument());
    expect(await live(el)).toBeInTheDocument();
  });

  it("shows the server's sentence when the post it should remove is live", async () => {
    const message = "The LinkedIn post is published, so it stays in this Campaign.";
    vi.mocked(campaignsApi.setPostInclusion).mockRejectedValue(new APIError(message, "POST_PUBLISHED", 409));
    show([post("linkedin", { publish_error: "LinkedIn refused the post." })], { unknownResultPlatforms: [] });
    const el = await card("LinkedIn");
    fireEvent.click(await within(el).findByRole("button", { name: "Options for the LinkedIn post" }));
    const reads = vi.mocked(campaignsApi.getPostFormats).mock.calls.length;
    fireEvent.click(await screen.findByRole("menuitem", { name: "Remove from Campaign" }));
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(message, "error", { about: ["camp-1:linkedin"] }));
    await waitFor(() => expect(vi.mocked(campaignsApi.getPostFormats).mock.calls.length).toBeGreaterThan(reads));
    expect(within(el).queryByText("Not in this Campaign.")).toBeNull();
  });
});

describe("a post is being sent while others wait", () => {
  const post = (platform: string) => ({
    platform, post_format: "feed", available_formats: ["feed"], publish_ready: true, included: true, status: "pending",
    validation: { valid: true, messages: [] },
  });
  const show = (publishingPlatforms?: string[]) => {
    vi.mocked(campaignsApi.getPostFormats).mockResolvedValue({
      posts: [post("x"), post("linkedin"), post("threads")],
    } as never);
    renderEditors({
      initialXPost: "Hi",
      initialLinkedInPost: "Hi",
      initialThreadsPost: "Hi",
      readOnly: true,
      campaignStatus: { key: "publishing" },
      publishJob: { id: "j", status: "in_progress", error_details: null, attempt_count: 1 },
      publishingPlatforms,
      scheduleRuns: [{ scheduled_at: "2099-01-05T09:00:00", platforms: ["x"] }],
    } as never);
  };
  const badge = async (name: string) =>
    (await screen.findByRole("heading", { name })).closest("[data-social-section]")!.querySelector("[data-family]");

  it("only that one reads Publishing: the others have their time, or are Approved", async () => {
    show(["linkedin"]);
    await waitFor(async () => expect(await badge("LinkedIn")).toHaveTextContent("Publishing"));
    expect(await badge("X")).toHaveTextContent(/^Scheduled/);
    expect(await badge("Threads")).toHaveTextContent("Approved");
    // The foot of the card says the same as its badge.
    expect(screen.getByText("Publishing to LinkedIn")).toBeInTheDocument();
    expect(screen.queryByText("Publishing to X")).toBeNull();
    expect(screen.queryByText("Publishing to Threads")).toBeNull();
  });

  it.each([undefined, []])("says Publishing on each while nobody names it: %j", async (named) => {
    show(named);
    for (const name of ["LinkedIn", "X", "Threads"]) {
      await waitFor(async () => expect(await badge(name)).toHaveTextContent("Publishing"));
    }
  });
});
