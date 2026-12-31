/** Story 32-6: the YouTube Short on the Campaign page, with a pretend server behind the real cards. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SocialPostEditors } from "@/components/campaigns/SocialPostEditors";
import { APIError, campaignMediaApi, campaignVideosApi, campaignsApi, publishingApi } from "@/lib/api";
import { SaveTracker, SaveTrackerProvider } from "@/lib/saveTracker";
import type { CampaignPostFormatState } from "@/lib/types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }) }));
vi.mock("@/lib/api", () => ({
  campaignsApi: {
    patch: vi.fn(),
    patchImage: vi.fn(),
    getPostFormats: vi.fn(),
    setPostFormat: vi.fn(),
    setPostInclusion: vi.fn(),
    setPostContent: vi.fn(),
    retryPublish: vi.fn(),
    confirmLive: vi.fn(),
  },
  jobsApi: { get: vi.fn() },
  campaignMediaApi: { list: vi.fn(), upload: vi.fn(), setSelection: vi.fn(), patchAlt: vi.fn(), remove: vi.fn() },
  campaignVideosApi: { list: vi.fn(), startUpload: vi.fn(), confirm: vi.fn(), remove: vi.fn() },
  publishingApi: { listConnections: vi.fn() },
  APIError: class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code = "ERR", status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  },
}));
const ui = vi.hoisted(() => ({ addToast: vi.fn(), settleToasts: vi.fn() }));
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) => selector(ui),
}));

const TITLE = "Three pricing mistakes we made";
const VIDEO = {
  id: "v1",
  status: "ready",
  url: "https://example.test/v.mp4",
  filename: "launch-teaser.mp4",
  created_at: "",
  expires_at: null,
  metadata: { duration_seconds: 24, width: 1080, height: 1920 },
  fits: [{ platform: "youtube", post_format: "short", fits: true, messages: [] }],
};

const OTHER_VIDEO = { ...VIDEO, id: "v2", filename: "second-take.mp4" };
const LIMITS = { max_bytes: 1, containers: [], container_summary: "", mime_types: ["video/mp4"], extensions: [".mp4"], max_items: 5 };

function short(over: Partial<CampaignPostFormatState> = {}, content: Record<string, unknown> = {}): CampaignPostFormatState {
  return {
    platform: "youtube",
    post_format: "short",
    available_formats: ["short"],
    publishable_formats: ["short"],
    publish_ready: true,
    locked: false,
    included: true,
    media_refs: ["v1"],
    validation: { valid: true, messages: [] },
    content: { title: TITLE, caption: "", visibility: "public", made_for_kids: null, altered_content: false, ...content },
    ...over,
  } as CampaignPostFormatState;
}
const post = (platform: string, over: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState =>
  ({ platform, post_format: "feed", available_formats: ["feed"], publishable_formats: ["feed"], locked: false, included: true, ...over }) as CampaignPostFormatState;

/** What the pretend server holds; a save changes it, a read answers with it. */
let posts: CampaignPostFormatState[] = [];
let channelMadeForKids: boolean | null = false;
let tracker = new SaveTracker();
/** A new Campaign for each test: a save left waiting would hold the next one back. */
let campaignId = "";
let count = 0;
const onPostSaved = vi.fn();

/** The server's own way to save a Short: only what was sent changes, the video too. */
function store(platform: string, body: Record<string, unknown>): CampaignPostFormatState {
  const { items, ...fields } = body;
  const now = posts.find((p) => p.platform === platform) as CampaignPostFormatState;
  const next = {
    ...now,
    ...(items ? { media_refs: (items as { media_item_id: string }[]).map((item) => item.media_item_id) } : {}),
    content: { ...now.content, ...fields },
    campaign_status: "pending_approval",
  } as CampaignPostFormatState;
  posts = posts.map((p) => (p.platform === platform ? next : p));
  return next;
}

beforeEach(() => {
  vi.clearAllMocks();
  posts = [short()];
  campaignId = `c${(count += 1)}`;
  channelMadeForKids = false;
  tracker = new SaveTracker();
  vi.mocked(campaignsApi.getPostFormats).mockImplementation((async () => ({ posts })) as never);
  vi.mocked(campaignMediaApi.setSelection).mockImplementation((async (_id: string, platform: string, body: Record<string, unknown>) =>
    store(platform, body)) as never);
  vi.mocked(campaignMediaApi.list).mockResolvedValue({ items: [] } as never);
  vi.mocked(campaignVideosApi.list).mockResolvedValue({
    items: [VIDEO],
    upload_limits: LIMITS,
    formats: [],
  } as never);
  vi.mocked(publishingApi.listConnections).mockImplementation((async () => ({
    youtube_available: true,
    items: [
      {
        platform: "youtube",
        connected: true,
        channel_id: "UC123",
        channel_title: "Acme Studio",
        channel_handle: "@acmestudio",
        made_for_kids: channelMadeForKids,
      },
    ],
  })) as never);
});

function open(props: Partial<React.ComponentProps<typeof SocialPostEditors>> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SaveTrackerProvider tracker={tracker}>
        <SocialPostEditors campaignId={campaignId} clientId="cl1" initialXPost="" initialLinkedInPost="" onPostSaved={onPostSaved} {...props} />
      </SaveTrackerProvider>
    </QueryClientProvider>,
  );
}
/** Every save waits here until the test answers it, or refuses it. */
function holdSaves() {
  const waiting: { answer: () => void; refuse: (err: unknown) => void }[] = [];
  vi.mocked(campaignMediaApi.setSelection).mockImplementation(((_id: string, platform: string, body: Record<string, unknown>) =>
    new Promise((resolve, reject) => waiting.push({ answer: () => resolve(store(platform, body)), refuse: reject }))) as never);
  return waiting;
}
const soon = () => act(async () => void (await new Promise((r) => setTimeout(r, 20))));
const card = async () => within(await screen.findByRole("region", { name: "YouTube" }));
/** Chooses a video in the picker of the card. */
async function pick(c: Awaited<ReturnType<typeof card>>, name: RegExp) {
  fireEvent.click(c.getByRole("button", { name: "Choose from media" }));
  const dialog = within(await screen.findByRole("dialog"));
  fireEvent.click(await dialog.findByRole("button", { name }));
  fireEvent.click(dialog.getByRole("button", { name: "Save media" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
}
const title = () => screen.findByRole("textbox", { name: /^Title/ });
const description = () => screen.findByRole("textbox", { name: "Description" });
const radio = (name: string) => screen.getByRole("radio", { name });
const save = () => act(async () => void (await tracker.flushAll()));
const sent = () => vi.mocked(campaignMediaApi.setSelection).mock.calls.map((call) => call[2]);

describe("Add YouTube", () => {
  it("a connected channel gets a card with what a new Short starts with, and nothing is said about children for the person", async () => {
    channelMadeForKids = null;
    posts = [short({ media_refs: [], validation: { valid: false, messages: ["choose a video", "say if this video is made for kids"] } })];
    open();
    expect(await title()).toHaveValue(TITLE);
    expect(screen.getByText("30 / 100")).toBeInTheDocument();
    expect(await description()).toHaveValue("");
    expect(screen.getByText("Optional. PersonPress adds nothing to it.")).toBeInTheDocument();
    expect(radio("Public")).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Altered or synthetic content/ })).not.toBeChecked();
    await screen.findByText("YouTube needs an answer. Choose Yes if children are the main audience.");
    expect(radio("No")).not.toBeChecked();
    expect(radio("Yes")).not.toBeChecked();
    // A preview needs a video.
    expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
  });

  it("before the channel is known, no answer about children shows", async () => {
    vi.mocked(publishingApi.listConnections).mockReturnValue(new Promise(() => undefined) as never);
    open();
    await title();
    expect(radio("No")).not.toBeChecked();
    expect(radio("Yes")).not.toBeChecked();
    expect(screen.queryByText("From your answer for this channel.")).toBeNull();
  });

  it("without YouTube nothing about it shows", async () => {
    posts = [post("x")];
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [], youtube_available: false } as never);
    const { container } = open();
    await screen.findByRole("region", { name: "X" });
    await screen.findByText(/to post there/);
    expect(container.textContent).not.toContain("YouTube");
  });

  it("offers to connect YouTube once it is available", async () => {
    posts = [post("x"), post("linkedin"), post("instagram"), post("facebook_page"), post("threads")];
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [], youtube_available: true } as never);
    open();
    expect((await screen.findByRole("link", { name: "Connect" })).closest("p")).toHaveTextContent("Connect YouTube to post there.");
  });
});

describe("Edit texts", () => {
  it("saves only the text that changed, without the video", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "New title" } });
    await save();
    expect(sent()).toEqual([{ title: "New title" }]);
    expect(await title()).toHaveValue("New title");
    expect(tracker.hasUnsaved()).toBe(false);
  });

  it("leaving two fields quickly sends the text once", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "Once" } });
    await act(async () => void (await Promise.all([tracker.flushAll(), tracker.flushAll()])));
    await save();
    expect(sent()).toHaveLength(1);
    expect(tracker.hasUnsaved()).toBe(false);
  });

  it("Enter does nothing in the title, and a pasted line break becomes a space", async () => {
    open();
    const field = await title();
    expect(fireEvent.keyDown(field, { key: "Enter" })).toBe(false);
    fireEvent.change(field, { target: { value: "One\r\ntwo\nthree" } });
    expect(field).toHaveValue("One two three");
  });

  it("an empty title says so after the person leaves the field", async () => {
    open();
    const field = await title();
    fireEvent.change(field, { target: { value: "" } });
    expect(screen.queryByText("Add a title.")).toBeNull();
    fireEvent.blur(field);
    expect(await screen.findByText("Add a title.")).toBeInTheDocument();
    expect(field).toHaveAttribute("aria-invalid", "true");
  });

  it("a title with a sign stays unsaved and does not hold the description back", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "a < b" } });
    fireEvent.change(await description(), { target: { value: "Good" } });
    await save();
    expect(sent()).toEqual([{ caption: "Good" }]);
    expect(await screen.findByText("YouTube does not allow < or > in a title. Remove them to save.")).toBeInTheDocument();
    expect(await title()).toHaveValue("a < b");
  });

  it("a late answer never replaces what the person typed since", async () => {
    let answer: () => void = () => undefined;
    vi.mocked(campaignMediaApi.setSelection).mockImplementationOnce(((_id: string, platform: string, body: Record<string, unknown>) =>
      new Promise((resolve) => (answer = () => resolve(store(platform, body))))) as never);
    open();
    fireEvent.change(await title(), { target: { value: "First" } });
    let flushed: Promise<unknown> = Promise.resolve();
    act(() => void (flushed = tracker.flushAll()));
    await waitFor(() => expect(campaignMediaApi.setSelection).toHaveBeenCalledTimes(1));
    fireEvent.change(await title(), { target: { value: "First and more" } });
    await act(async () => {
      answer();
      await flushed;
    });
    expect(await title()).toHaveValue("First and more");
    await save();
    expect(sent().at(-1)).toEqual({ title: "First and more" });
    expect(posts[0].content).toMatchObject({ title: "First and more" });
  });

  it("a failed save keeps the text and says so", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(new Error("offline"));
    open();
    fireEvent.change(await description(), { target: { value: "Typed" } });
    await save();
    expect(await screen.findByText("This post could not be saved. Try again.")).toBeInTheDocument();
    expect(await description()).toHaveValue("Typed");
    expect(tracker.hasUnsaved()).toBe(true);
  });
});

describe("Long description", () => {
  it("counts bytes, warns near the limit and does not save above it", async () => {
    open();
    const field = await description();
    fireEvent.change(field, { target: { value: "é".repeat(2250) } });
    expect(screen.getByText("Almost at YouTube's limit.")).toBeInTheDocument();
    fireEvent.change(field, { target: { value: "é".repeat(2501) } });
    expect(await screen.findByText("The description is too long for YouTube. Shorten it to save.")).toBeInTheDocument();
    await save();
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
    expect(field).toHaveValue("é".repeat(2501));
  });
});

describe("Choose visibility, children, altered", () => {
  it("each choice saves at once on its own, is announced, and its line follows", async () => {
    open();
    await title();
    await screen.findByText("From your answer for this channel.");
    expect(radio("No")).toBeChecked();
    expect(screen.getByText("Anyone on YouTube can find and watch it.")).toBeInTheDocument();

    fireEvent.click(radio("Unlisted"));
    expect(await screen.findByText("Visibility saved: Unlisted.")).toBeInTheDocument();
    expect(screen.getByText("Only people with the link can watch it.")).toBeInTheDocument();
    fireEvent.click(radio("Yes"));
    expect(await screen.findByText("Made for kids saved: Yes.")).toBeInTheDocument();
    expect(screen.getByText("Changed for this post.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: /Altered or synthetic content/ }));
    expect(await screen.findByText("Altered or synthetic content on.")).toBeInTheDocument();

    expect(sent()).toEqual([{ visibility: "unlisted" }, { made_for_kids: true }, { altered_content: true }]);
  });

  it("an answer for one post says so when the channel has none", async () => {
    channelMadeForKids = null;
    posts = [short({}, { made_for_kids: false })];
    open();
    expect(await screen.findByText("For this post only.")).toBeInTheDocument();
    expect(radio("No")).toBeChecked();
  });

  it("a failed choice goes back and says so under its control", async () => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(new Error("offline"));
    open();
    await title();
    fireEvent.click(radio("Private"));
    expect(await screen.findByText("Could not save the change. Try again.")).toBeInTheDocument();
    await waitFor(() => expect(radio("Public")).toBeChecked());
  });

  it.each([
    [403, "Your plan has ended.", "Your plan has ended."],
    [409, "This post is publishing.", "This post is publishing."],
    [500, "Internal error", "Could not save the change. Try again."],
  ])("a choice that ends with %i says: %s", async (status, message, shown) => {
    vi.mocked(campaignMediaApi.setSelection).mockRejectedValueOnce(new APIError(message, "X", status));
    open();
    await title();
    fireEvent.click(radio("Private"));
    expect(await screen.findByText(shown)).toBeInTheDocument();
  });

  it("a choice that fails after its fields are gone says so in a toast", async () => {
    const waiting = holdSaves();
    const { unmount } = open();
    await title();
    fireEvent.click(radio("Private"));
    await waitFor(() => expect(waiting).toHaveLength(1));
    unmount();
    await act(async () => waiting[0].refuse(new APIError("This post is publishing.", "X", 409)));
    await waitFor(() =>
      expect(ui.addToast).toHaveBeenCalledWith(
        "Your change to the YouTube post was not saved. This post is publishing.",
        "error",
        expect.anything(),
      ),
    );
    await soon();
    expect(tracker.hasUnsaved()).toBe(false);
  });
});

describe("Both edited quickly", () => {
  it("a choice made while a text saves keeps both, one save after the other", async () => {
    const waiting: (() => void)[] = [];
    vi.mocked(campaignMediaApi.setSelection).mockImplementation(((_id: string, platform: string, body: Record<string, unknown>) =>
      new Promise((resolve) => waiting.push(() => resolve(store(platform, body))))) as never);
    open();
    fireEvent.change(await title(), { target: { value: "Quick" } });
    let flushed: Promise<unknown> = Promise.resolve();
    act(() => void (flushed = tracker.flushAll()));
    await waitFor(() => expect(waiting).toHaveLength(1));
    fireEvent.click(radio("Private"));
    fireEvent.change(await description(), { target: { value: "Still typing" } });
    await act(async () => void (await new Promise((r) => setTimeout(r, 20))));
    // The second save waits for the first answer.
    expect(waiting).toHaveLength(1);
    await act(async () => {
      waiting[0]();
      await flushed;
    });
    await waitFor(() => expect(waiting).toHaveLength(2));
    await act(async () => waiting[1]());
    await waitFor(() => expect(posts[0].content).toMatchObject({ title: "Quick", visibility: "private" }));
    expect(await title()).toHaveValue("Quick");
    expect(await description()).toHaveValue("Still typing");
    expect(radio("Private")).toBeChecked();
  });

  it("a text saved from an old page keeps the video that was chosen since", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "Later" } });
    posts = [short({ media_refs: ["v2"] })];
    await save();
    expect(sent()).toEqual([{ title: "Later" }]);
    expect(posts[0].media_refs).toEqual(["v2"]);
  });
});

describe("Saves in turn", () => {
  beforeEach(() => {
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ items: [VIDEO, OTHER_VIDEO], upload_limits: LIMITS, formats: [] } as never);
  });

  it("a title and a choice wait for a media save without an answer, and the new video stays", async () => {
    const waiting = holdSaves();
    open();
    const c = await card();
    fireEvent.click(c.getByRole("button", { name: "Choose from media" }));
    const dialog = within(await screen.findByRole("dialog"));
    fireEvent.click(await dialog.findByRole("button", { name: /second-take\.mp4/ }));
    fireEvent.click(dialog.getByRole("button", { name: "Save media" }));
    await waitFor(() => expect(waiting).toHaveLength(1));
    fireEvent.change(await screen.findByLabelText(/^Title/), { target: { value: "After the video" } });
    act(() => void tracker.flushAll());
    fireEvent.click(document.querySelector<HTMLElement>('[role="radio"][aria-checked="false"]') as HTMLElement);
    await soon();
    expect(waiting).toHaveLength(1);
    for (const n of [1, 2, 3]) {
      await waitFor(() => expect(waiting).toHaveLength(n));
      await act(async () => waiting[n - 1].answer());
    }
    expect(sent()).toEqual([
      { items: [{ media_item_id: "v2" }] },
      { title: "After the video" },
      { visibility: "unlisted" },
    ]);
    await waitFor(() => expect(tracker.hasUnsaved()).toBe(false));
    expect(posts[0]).toMatchObject({ media_refs: ["v2"], content: { title: "After the video", visibility: "unlisted" } });
    expect(await c.findByText("second-take.mp4")).toBeInTheDocument();
  });

  it("Remove from post takes the video off and keeps the texts, with one request and one read after it", async () => {
    posts = [short({}, { title: "Kept" })];
    open();
    const c = await card();
    fireEvent.click(await c.findByRole("button", { name: /Remove from post/ }));
    expect(await c.findByText("No media chosen for this Short yet.")).toBeInTheDocument();
    await soon();
    expect(sent()).toEqual([{ items: [] }]);
    expect(await title()).toHaveValue("Kept");
    expect(campaignsApi.getPostFormats).toHaveBeenCalledTimes(2);
  });

  it("nothing is read before a save, so a read that hangs holds nothing back", async () => {
    open();
    await title();
    vi.mocked(campaignsApi.getPostFormats).mockReturnValue(new Promise(() => undefined) as never);
    fireEvent.change(await title(), { target: { value: "Saved" } });
    await save();
    fireEvent.click(radio("Unlisted"));
    await waitFor(() => expect(sent()).toEqual([{ title: "Saved" }, { visibility: "unlisted" }]));
    // The page loaded once; the next read came after the first save.
    expect(vi.mocked(campaignMediaApi.setSelection).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(campaignsApi.getPostFormats).mock.invocationCallOrder[1],
    );
  });

  it("with a deleted video or one that is not ready, texts and choices still save", async () => {
    for (const status of ["removed", "pending"]) {
      posts = [short({ validation: { valid: false, messages: ["choose another video"] } as never })];
      campaignId = `${campaignId}-${status}`;
      vi.mocked(campaignMediaApi.setSelection).mockClear();
      vi.mocked(campaignVideosApi.list).mockResolvedValue({
        items: [{ ...VIDEO, status, removed_at: status === "removed" ? "2027-01-09T17:00:00Z" : null }],
        upload_limits: LIMITS,
        formats: [],
      } as never);
      const { unmount } = open();
      fireEvent.change(await title(), { target: { value: "Still saves" } });
      await save();
      fireEvent.click(radio("Private"));
      await waitFor(() => expect(sent()).toEqual([{ title: "Still saves" }, { visibility: "private" }]));
      expect(screen.queryByRole("alert")).toBeNull();
      unmount();
    }
  });
});

describe("One of two texts refused by the server", () => {
  const BAD = "YouTube does not take this title.";
  /** The server refuses the title, alone or together with the description, and does not name the field. */
  function refuseTitle() {
    vi.mocked(campaignMediaApi.setSelection).mockImplementation((async (_id: string, platform: string, body: Record<string, unknown>) => {
      if ("title" in body) throw new APIError(BAD, "SHORT_TEXT_NOT_ALLOWED", 422);
      return store(platform, body);
    }) as never);
  }

  it("the other one is saved, and the reason stands at the refused field", async () => {
    refuseTitle();
    open();
    fireEvent.change(await title(), { target: { value: "Refused" } });
    fireEvent.change(await description(), { target: { value: "Fine" } });
    await save();
    expect(posts[0].content).toMatchObject({ title: TITLE, caption: "Fine" });
    expect(await title()).toHaveAccessibleDescription(expect.stringContaining(BAD));
    expect(await description()).not.toHaveAttribute("aria-invalid", "true");
    expect(tracker.hasUnsaved()).toBe(true);
  });

  it("an old refusal does not come back on a title that was corrected meanwhile", async () => {
    const waiting = holdSaves();
    open();
    fireEvent.change(await title(), { target: { value: "Refused" } });
    let flushed: Promise<unknown> = Promise.resolve();
    act(() => void (flushed = tracker.flushAll()));
    await waitFor(() => expect(waiting).toHaveLength(1));
    fireEvent.change(await title(), { target: { value: "Corrected" } });
    await act(async () => {
      waiting[0].refuse(new APIError(BAD, "SHORT_TEXT_NOT_ALLOWED", 422));
      await flushed;
    });
    expect(await title()).toHaveValue("Corrected");
    expect(screen.queryByText(BAD)).toBeNull();
    expect(tracker.hasUnsaved()).toBe(true);
  });
});

describe("Approve, publishing and Retry wait for the saves", () => {
  const FAILED_NOW = () => [failed("Google did not answer in time.")];
  const retryButton = async () => (await card()).findByRole("button", { name: "Retry YouTube" });

  it("a choice on its way holds a Retry, which then goes once", async () => {
    posts = FAILED_NOW();
    vi.mocked(campaignsApi.retryPublish).mockReturnValue(new Promise(() => undefined) as never);
    const waiting = holdSaves();
    open(FAILED);
    const button = await retryButton();
    fireEvent.click(radio("Unlisted"));
    expect(tracker.status("post-choice-youtube-visibility")).toBe("saving");
    fireEvent.click(button);
    fireEvent.click(button);
    await soon();
    expect(campaignsApi.retryPublish).not.toHaveBeenCalled();
    await act(async () => waiting[0].answer());
    await waitFor(() => expect(campaignsApi.retryPublish).toHaveBeenCalledTimes(1));
    expect(campaignsApi.retryPublish).toHaveBeenCalledWith(campaignId, "youtube");
  });

  it("a save that fails stops the Retry and says so; the choice went back, so the next one goes", async () => {
    posts = FAILED_NOW();
    vi.mocked(campaignsApi.retryPublish).mockReturnValue(new Promise(() => undefined) as never);
    const waiting = holdSaves();
    open(FAILED);
    const button = await retryButton();
    fireEvent.click(radio("Unlisted"));
    fireEvent.click(button);
    // Approve, Publish now and Schedule ask the same tracker.
    const approve = tracker.flushAll();
    await waitFor(() => expect(waiting).toHaveLength(1));
    await act(async () => waiting[0].refuse(new Error("offline")));
    expect(await approve).toBe(false);
    await waitFor(() =>
      expect(ui.addToast).toHaveBeenCalledWith("Some changes are not saved. Retry them first.", "error", expect.anything()),
    );
    expect(campaignsApi.retryPublish).not.toHaveBeenCalled();
    await waitFor(() => expect(radio("Public")).toBeChecked());
    expect(tracker.hasUnsaved()).toBe(false);
    fireEvent.click(await retryButton());
    await waitFor(() => expect(campaignsApi.retryPublish).toHaveBeenCalledTimes(1));
  });

  it("an unsaved text of another platform is saved before the Retry too", async () => {
    posts = [...FAILED_NOW(), post("x")];
    vi.mocked(campaignsApi.retryPublish).mockReturnValue(new Promise(() => undefined) as never);
    vi.mocked(campaignsApi.patch).mockResolvedValue({ status: "failed" } as never);
    open({ ...FAILED, initialXPost: "x" });
    const button = await retryButton();
    fireEvent.change(within(screen.getByRole("region", { name: "X" })).getByLabelText("Post text"), { target: { value: "new x" } });
    fireEvent.click(button);
    await waitFor(() => expect(campaignsApi.retryPublish).toHaveBeenCalled());
    expect(vi.mocked(campaignsApi.patch).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(campaignsApi.retryPublish).mock.invocationCallOrder[0],
    );
  });

  it("an edit that sent the Campaign back to review stops the Retry without an error", async () => {
    posts = FAILED_NOW();
    open({ ...FAILED, isBackInReview: () => true });
    const button = await retryButton();
    fireEvent.change(await title(), { target: { value: "Edited" } });
    fireEvent.click(button);
    await waitFor(() => expect(posts[0].content).toMatchObject({ title: "Edited" }));
    await soon();
    expect(campaignsApi.retryPublish).not.toHaveBeenCalled();
    expect(ui.addToast).not.toHaveBeenCalled();
  });

  it("a finished save does not clear the entry of a newer one", async () => {
    const waiting = holdSaves();
    open();
    await title();
    fireEvent.click(radio("Unlisted"));
    await waitFor(() => expect(waiting).toHaveLength(1));
    const newer = vi.fn().mockResolvedValue(true);
    act(() => tracker.set("post-choice-youtube-visibility", { status: "saving", flush: newer }));
    await act(async () => waiting[0].answer());
    await soon();
    expect(tracker.status("post-choice-youtube-visibility")).toBe("saving");
  });
});

describe("Which card shows", () => {
  const offered = () => short({ included: false, media_refs: [], content: null } as never);

  it("connected but not in the Campaign: a page that cannot change says nothing", async () => {
    posts = [post("x"), offered()];
    open({ readOnly: true });
    await screen.findByRole("region", { name: "X" });
    await soon();
    expect(screen.queryByRole("region", { name: "YouTube" })).toBeNull();
  });

  it("with an unknown result it shows all the same, to answer", async () => {
    posts = [post("x"), offered()];
    open({ readOnly: true, ...FAILED, unknownResultPlatforms: ["youtube"] });
    expect(await (await card()).findByRole("button", { name: /It is live|YouTube.* is live/ })).toBeInTheDocument();
  });

  it("an editable page offers Add, and Add brings the fields", async () => {
    posts = [offered()];
    vi.mocked(campaignsApi.setPostInclusion).mockImplementation((async () => {
      posts = [short()];
      return posts[0];
    }) as never);
    open();
    const c = await card();
    const add = await c.findByRole("button", { name: /^Add/ });
    expect(c.queryByRole("textbox")).toBeNull();
    fireEvent.click(add);
    expect(await title()).toHaveValue(TITLE);
    expect(campaignsApi.setPostInclusion).toHaveBeenCalledWith(campaignId, "youtube", true);
  });

  it("while the posts load it says so, without a field", async () => {
    vi.mocked(campaignsApi.getPostFormats).mockReturnValue(new Promise(() => undefined) as never);
    open({ metaContext: { youtube: true } });
    const c = await card();
    expect(c.getByText("Loading this post.")).toHaveAttribute("role", "status");
    expect(c.queryByRole("textbox")).toBeNull();
  });

  it.each([false, true])("when they did not load, a button loads them again (read-only: %s)", async (readOnly) => {
    vi.mocked(campaignsApi.getPostFormats).mockRejectedValue(new Error("offline"));
    open({ metaContext: { youtube: true }, readOnly });
    const c = await card();
    expect(await c.findByRole("alert")).toHaveTextContent("This post did not load.");
    expect(c.queryByRole("textbox")).toBeNull();
    vi.mocked(campaignsApi.getPostFormats).mockImplementation((async () => ({ posts })) as never);
    fireEvent.click(c.getByRole("button", { name: "Try again" }));
    if (!readOnly) expect(await title()).toHaveValue(TITLE);
    await waitFor(() => expect(c.queryByRole("alert")).toBeNull());
    // The button is gone: a keyboard goes on from the card.
    expect(c.getByRole("heading", { name: "YouTube" })).toHaveFocus();
    expect((await screen.findAllByText(readOnly ? TITLE : "launch-teaser.mp4")).length).toBeGreaterThan(0);
  });

  it("names the channel by its title and its handle", async () => {
    open();
    expect(await (await card()).findByText("Acme Studio, @acmestudio")).toBeInTheDocument();
  });
});

describe("The channel is not there", () => {
  it("its answer did not load: the question about children says so", async () => {
    vi.mocked(publishingApi.listConnections).mockRejectedValue(new Error("offline"));
    open();
    expect(await screen.findByText("Your channel's answer did not load.")).toBeInTheDocument();
    expect(radio("No")).not.toBeChecked();
    expect(radio("Yes")).not.toBeChecked();
  });

  it("disconnected: the question about children says to connect it", async () => {
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [], youtube_available: true } as never);
    open();
    expect(await (await card()).findByText("Connect YouTube to post there.")).toBeInTheDocument();
  });

  it("not available yet: only a Campaign that has a Short hears about it", async () => {
    posts = [post("x")];
    vi.mocked(publishingApi.listConnections).mockResolvedValue({ items: [], youtube_available: false } as never);
    const { unmount } = open();
    await screen.findByText(/to post there/);
    expect(screen.queryByText("Connecting YouTube is not available yet.")).toBeNull();
    unmount();
    open({ failedPlatforms: ["youtube"] });
    expect(await screen.findByText("Connecting YouTube is not available yet.")).toBeInTheDocument();
  });
});

describe("Limits of the texts", () => {
  it("100 characters save, 101 do not", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "a".repeat(101) } });
    await save();
    expect(sent()).toEqual([]);
    expect(await screen.findByText("1 character over the limit. Shorten it to save.")).toBeInTheDocument();
    fireEvent.change(await title(), { target: { value: "a".repeat(100) } });
    await save();
    expect(sent()).toEqual([{ title: "a".repeat(100) }]);
    expect(screen.getByText("100 / 100")).toBeInTheDocument();
  });

  it("a sign in the description does not hold the title back", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "Good title" } });
    fireEvent.change(await description(), { target: { value: "a > b" } });
    await save();
    expect(sent()).toEqual([{ title: "Good title" }]);
    expect(await screen.findByText("YouTube does not allow < or > in a description. Remove them to save.")).toBeInTheDocument();
  });

  it("Add a title. goes away while the person is in the field again", async () => {
    open();
    const field = await title();
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.blur(field);
    expect(await screen.findByText("Add a title.")).toBeInTheDocument();
    fireEvent.change(field, { target: { value: "a" } });
    fireEvent.change(field, { target: { value: "" } });
    expect(screen.queryByText("Add a title.")).toBeNull();
    fireEvent.blur(field);
    fireEvent.change(field, { target: { value: " " } });
    expect(screen.queryByText("Add a title.")).toBeNull();
  });
});

describe("Approved Campaign goes back to review", () => {
  it("tells the page after a text and after a choice", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "Changed" } });
    await save();
    expect(onPostSaved).toHaveBeenCalledWith("youtube", "pending_approval");
    onPostSaved.mockClear();
    fireEvent.click(radio("Unlisted"));
    await waitFor(() => expect(onPostSaved).toHaveBeenCalledWith("youtube", "pending_approval"));
  });
});

describe("Publishing", () => {
  it("shows the percent, announces only the phase, and has no field to change", async () => {
    posts = [short({ publish_activity: { phase: "uploading", in_flight: true, percent: 40 } })];
    open();
    const c = await card();
    expect(await c.findByText("YouTube: sending the video, 40 percent sent.")).toBeInTheDocument();
    expect(c.getByText("Publishing to YouTube")).toBeInTheDocument();
    // Once on the page, not again in the list above the cards.
    expect(screen.getAllByText("YouTube: sending the video, 40 percent sent.")).toHaveLength(1);
    const live = screen.getAllByRole("status").map((el) => el.textContent);
    expect(live.filter((text) => text === "YouTube: sending the video.")).toHaveLength(1);
    expect(live.join(" ")).not.toContain("40 percent");
    expect([...document.querySelectorAll("[aria-live]")].map((el) => el.textContent).join(" ")).not.toContain("40 percent");
    expect(c.queryByRole("textbox")).toBeNull();
    expect(c.queryByRole("radio")).toBeNull();
  });
});

describe("Publishing starts", () => {
  const phase = () => document.querySelector("[data-youtube-phase]");
  /** The posts as the server has them after `posts` changed. */
  function openWithClient(props: Partial<React.ComponentProps<typeof SocialPostEditors>> = {}) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <SaveTrackerProvider tracker={tracker}>
          <SocialPostEditors campaignId={campaignId} clientId="cl1" initialXPost="" initialLinkedInPost="" {...props} />
        </SaveTrackerProvider>
      </QueryClientProvider>,
    );
    return () => act(async () => void (await client.invalidateQueries()));
  }

  it("the live region is there before the first phase, and the same one says it", async () => {
    const reload = openWithClient();
    await title();
    const region = phase();
    expect(region).toHaveAttribute("role", "status");
    expect(region).toBeEmptyDOMElement();
    posts = [short({ publish_activity: { phase: "uploading", in_flight: true, percent: 10 } as never })];
    await reload();
    await waitFor(() => expect(region).toHaveTextContent("YouTube: sending the video."));
    expect(phase()).toBe(region);
  });

  it("text that was not saved stays on the card, to copy, and nothing fails in the background", async () => {
    const reload = openWithClient();
    fireEvent.change(await title(), { target: { value: "Not saved < title" } });
    fireEvent.change(await description(), { target: { value: "Not saved > text" } });
    await save();
    expect(tracker.status("post-text-youtube")).toBe("error");
    posts = [short({ publish_activity: { phase: "uploading", in_flight: true, percent: 10 } as never })];
    await reload();
    const c = await card();
    expect(await c.findByText("Some of your text is not saved. Copy it if you want to keep it.")).toBeInTheDocument();
    expect(c.getByText("Not saved < title")).toBeInTheDocument();
    expect(c.getByText("Not saved > text")).toBeInTheDocument();
    expect(c.getByRole("button", { name: /Copy title/ })).toBeInTheDocument();
    expect(c.getByRole("button", { name: /Copy description/ })).toBeInTheDocument();
    await waitFor(() => expect(tracker.hasUnsaved()).toBe(false));
    expect(await tracker.flushAll()).toBe(true);
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();
  });

  it.each([
    ["is out", { status: "published", locked: true }, {}],
    ["has a result nobody knows", { status: "failed", publish_error: "YouTube did not answer." }, { unknownResultPlatforms: ["youtube"] }],
  ])("the same for a post that %s", async (_name, state, props) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const page = (more: object) => (
      <QueryClientProvider client={client}>
        <SaveTrackerProvider tracker={tracker}>
          <SocialPostEditors campaignId={campaignId} clientId="cl1" initialXPost="" initialLinkedInPost="" {...more} />
        </SaveTrackerProvider>
      </QueryClientProvider>
    );
    const { rerender } = render(page({}));
    fireEvent.change(await title(), { target: { value: "a < b" } });
    await save();
    posts = [short(state as Partial<CampaignPostFormatState>)];
    rerender(page(props));
    await act(async () => void (await client.invalidateQueries()));
    expect(await (await card()).findByText("a < b")).toBeInTheDocument();
    await waitFor(() => expect(tracker.hasUnsaved()).toBe(false));
  });
});

const FAILED = {
  campaignStatus: { key: "failed", label: "Failed" },
  publishJob: { id: "j1", status: "failed", attempt_count: 1 },
  failedPlatforms: ["youtube"],
} as unknown as Partial<React.ComponentProps<typeof SocialPostEditors>>;
const failed = (publish_error: string, over: Partial<CampaignPostFormatState> = {}) =>
  short({ status: "failed", publish_error, ...over });

describe("Failed before YouTube had it", () => {
  it("offers Retry YouTube with the server's reason and no attempt count for a daily limit", async () => {
    const reason = "PersonPress has reached YouTube's upload limit for today, so this Short was not sent. Retry tomorrow.";
    posts = [failed(reason)];
    open(FAILED);
    const c = await card();
    expect(await c.findByText(reason)).toBeInTheDocument();
    expect(c.getByRole("button", { name: "Retry YouTube" })).toBeEnabled();
    expect(c.queryByText(/Attempt \d/)).toBeNull();
    expect(c.queryByRole("link", { name: /YouTube Studio/ })).toBeNull();
  });
});

describe("Refused or removed", () => {
  const REASON = "YouTube received the video but could not process it. Delete it in YouTube Studio, then choose another video here.";
  /** As the server gives a post whose video YouTube refused. */
  const refused = (over: Partial<CampaignPostFormatState> = {}) =>
    failed(REASON, {
      refused_video: { reason: REASON, on_post: true },
      validation: { valid: false, messages: [REASON] } as never,
      publish_ready: false,
      publish_activity: { phase: "failed", in_flight: false, reason: REASON } as never,
      ...over,
    });
  const studio = (c: Awaited<ReturnType<typeof card>>) => c.queryByRole("link", { name: /Open YouTube Studio/ });
  const retry = (c: Awaited<ReturnType<typeof card>>) => c.queryByRole("button", { name: /Retry|again/i });

  it("says why once on the whole page, what to do at the foot, and nowhere that the video fits", async () => {
    posts = [refused()];
    open(FAILED);
    const c = await card();
    await c.findByText("launch-teaser.mp4");
    expect(screen.getAllByText((text) => text.includes(REASON))).toHaveLength(1);
    expect(c.getByText("Not ready: choose another video.")).toBeInTheDocument();
    expect(c.queryByText(/Fits this/)).toBeNull();
    expect(screen.queryByText("Video publishing")).toBeNull();
    expect(studio(c)).toHaveAttribute("href", "https://studio.youtube.com");
    expect(retry(c)).toBeNull();
    expect(c.queryByText(/Attempt \d/)).toBeNull();
  });

  it("keeps the alert while the post waits and the refused video is still on it", async () => {
    posts = [refused({ status: "pending", publish_error: null, publish_activity: null } as never)];
    open();
    const c = await card();
    expect(await c.findByText(REASON)).toBeInTheDocument();
    expect(studio(c)).not.toBeNull();
  });

  it("a reason that only reads like a refusal keeps its Retry, without YouTube Studio", async () => {
    posts = [failed(REASON)];
    open(FAILED);
    const c = await card();
    expect(await c.findByRole("button", { name: "Retry YouTube" })).toBeInTheDocument();
    expect(studio(c)).toBeNull();
  });

  it("removed: no Retry; another video: Retry; the first one back: the reason again, no Retry", async () => {
    posts = [refused()];
    // The server looks at the video of each save.
    vi.mocked(campaignMediaApi.setSelection).mockImplementation((async (_id: string, platform: string, body: Record<string, unknown>) => {
      const next = store(platform, body);
      const [video] = next.media_refs ?? [];
      const messages = video === "v1" ? [REASON] : video ? [] : ["Choose a video."];
      const checked = {
        ...next,
        refused_video: { reason: REASON, on_post: video === "v1" },
        validation: { valid: messages.length === 0, messages },
        publish_ready: messages.length === 0,
      } as CampaignPostFormatState;
      posts = [checked];
      return checked;
    }) as never);
    vi.mocked(campaignVideosApi.list).mockResolvedValue({ items: [VIDEO, OTHER_VIDEO], upload_limits: LIMITS, formats: [] } as never);
    open(FAILED);
    const c = await card();

    fireEvent.click(await c.findByRole("button", { name: /Remove from post/ }));
    expect(await c.findByText("Not ready: choose a video.")).toBeInTheDocument();
    expect(retry(c)).toBeNull();
    expect(studio(c)).not.toBeNull();

    await pick(c, /second-take\.mp4/);
    expect(await c.findByRole("button", { name: "Retry YouTube" })).toBeInTheDocument();
    expect(c.getByText("Fits this Short.")).toBeInTheDocument();

    await pick(c, /launch-teaser\.mp4/);
    expect(await c.findByText("Not ready: choose another video.")).toBeInTheDocument();
    expect(c.getByText(REASON)).toBeInTheDocument();
    expect(studio(c)).not.toBeNull();
    expect(retry(c)).toBeNull();
    expect(c.queryByText("Fits this Short.")).toBeNull();
  });
});

describe("Result unknown", () => {
  it("asks the person, leads to the channel, and has no plain retry and no field", async () => {
    posts = [failed("YouTube did not answer.")];
    open({ ...FAILED, unknownResultPlatforms: ["youtube"] });
    const c = await card();
    expect(await c.findByRole("button", { name: /It is live|YouTube.* is live/ })).toBeInTheDocument();
    expect(c.getByRole("button", { name: /Post again anyway/ })).toBeInTheDocument();
    expect(await c.findByRole("link", { name: /Open Acme Studio on YouTube/ })).toHaveAttribute(
      "href",
      "https://www.youtube.com/channel/UC123",
    );
    expect(c.getByRole("link", { name: /Open YouTube Studio/ })).toHaveAttribute("href", "https://studio.youtube.com");
    expect(c.queryByRole("button", { name: "Retry YouTube" })).toBeNull();
    expect(c.queryByRole("textbox")).toBeNull();
    expect(campaignsApi.retryPublish).not.toHaveBeenCalled();
  });
});

describe("Published", () => {
  it("says who can watch it and that YouTube still works on it, with no control left", async () => {
    posts = [
      short(
        {
          status: "published",
          locked: true,
          still_processing: true,
          permalink: "https://www.youtube.com/shorts/abc",
          published_at: "2027-01-04T09:00:00",
          publish_activity: { phase: "timed_out", in_flight: false } as never,
        },
        { visibility: "private" },
      ),
    ];
    open({ readOnly: true });
    const c = await card();
    expect(await c.findByText("YouTube is still processing it, so it may take a while to appear.")).toBeInTheDocument();
    await c.findByText(/^Private\./);
    expect(c.getAllByText(/still processing/)).toHaveLength(1);
    expect(
      c.getByText("Only you and people you invite on YouTube can watch it. The link asks you to sign in."),
    ).toBeInTheDocument();
    expect(c.getByRole("link", { name: /View live/ })).toHaveAttribute("href", "https://www.youtube.com/shorts/abc");
    expect(c.queryByRole("radio")).toBeNull();
    // Nobody noted what was sent, and the channel's answer may have changed since.
    expect(c.queryByText(/ade for kids/)).toBeNull();
  });

  it.each([
    [true, "Public. Made for kids."],
    [false, "Public. Not made for kids."],
  ])("says what YouTube was told about children: %s", async (sentAnswer, line) => {
    channelMadeForKids = !sentAnswer;
    const state = { sent_made_for_kids: sentAnswer } as Partial<CampaignPostFormatState>;
    posts = [short({ status: "published", locked: true, ...state })];
    const { unmount } = open({ readOnly: true });
    expect(await (await card()).findByText(line)).toBeInTheDocument();
    unmount();
    posts = [failed("YouTube did not answer.", state)];
    open({ ...FAILED, unknownResultPlatforms: ["youtube"] });
    expect(await (await card()).findByText(line)).toBeInTheDocument();
  });

  it("an unlisted one says who can watch it", async () => {
    posts = [short({ status: "published", locked: true }, { visibility: "unlisted" })];
    open({ readOnly: true });
    const c = await card();
    const note = await c.findByText("Only people with the link can watch it.");
    expect(note).toBeInTheDocument();
    expect(c.queryByText(/asks you to sign in/)).toBeNull();
  });

  it("a public one adds nothing", async () => {
    posts = [short({ status: "published", locked: true, published_at: "2027-01-04T09:00:00", permalink: "https://www.youtube.com/shorts/abc" })];
    open({ readOnly: true });
    const c = await card();
    await c.findByRole("link", { name: /View live/ });
    expect(c.queryByText(/can watch it/)).toBeNull();
  });
});

describe("Preview", () => {
  it("is closed at first, then shows the typed texts and the choices", async () => {
    open();
    fireEvent.change(await title(), { target: { value: "Typed now" } });
    const button = screen.getByRole("button", { name: "Preview" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(document.querySelector("video")).toBeNull();
    await screen.findByText("From your answer for this channel.");
    fireEvent.click(button);
    expect(await screen.findByText("Public. Not made for kids.")).toBeInTheDocument();
    expect(screen.getAllByText("Typed now").length).toBeGreaterThan(1);
    await waitFor(() => expect(document.querySelector("video")).not.toBeNull());
  });
});

describe("the other platforms", () => {
  it("send the same requests as before, next to a YouTube card", async () => {
    posts = [
      post("x"),
      post("instagram", { post_format: "reel", available_formats: ["feed", "reel"], media_refs: ["v1"], content: { caption: "Old", share_to_feed: true } as never }),
      short(),
    ];
    vi.mocked(campaignsApi.patch).mockResolvedValue({ status: "draft" } as never);
    open({ initialXPost: "x" });
    await title();
    fireEvent.change(within(screen.getByRole("region", { name: "X" })).getByLabelText("Post text"), { target: { value: "new x" } });
    await save();
    expect(vi.mocked(campaignsApi.patch).mock.calls).toEqual([[campaignId, { x_post: "new x" }]]);
    expect(campaignMediaApi.setSelection).not.toHaveBeenCalled();

    fireEvent.change(within(screen.getByRole("region", { name: "Instagram" })).getByLabelText("Post text"), { target: { value: "New" } });
    await save();
    const calls = [...vi.mocked(campaignMediaApi.setSelection).mock.calls, ...vi.mocked(campaignsApi.setPostContent).mock.calls];
    expect(calls).toEqual([[campaignId, "instagram", { items: [{ media_item_id: "v1" }], caption: "New" }]]);
  });
});
