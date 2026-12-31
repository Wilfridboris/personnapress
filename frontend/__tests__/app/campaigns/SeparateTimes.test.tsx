/**
 * Story 36-6b: a separate time per platform. The Campaign page with its real
 * publish bar; only the server, the media tray and the editors are stand-ins.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApprovalGateClient } from "@/app/(app)/campaigns/[id]/ApprovalGateClient";
import { APIError } from "@/lib/api";
import { formatDateTime } from "@/lib/status";
import { SaveTracker } from "@/lib/saveTracker";
import type { Campaign, ScheduleRun } from "@/lib/types";

const api = vi.hoisted(() => ({
  approve: vi.fn(),
  schedule: vi.fn(),
  scheduleRuns: vi.fn(),
  reschedule: vi.fn(),
  cancelSchedule: vi.fn(),
  publishHeadless: vi.fn(),
  retryPublish: vi.fn(),
  publishNow: vi.fn(),
  getPostFormats: vi.fn(),
  get: vi.fn(),
  articleSchedule: vi.fn(),
  articleUnschedule: vi.fn(),
  connections: vi.fn(),
}));

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  campaignsApi: {
    approve: api.approve,
    schedule: api.schedule,
    scheduleRuns: api.scheduleRuns,
    reschedule: api.reschedule,
    cancelSchedule: api.cancelSchedule,
    publishHeadless: api.publishHeadless,
    retryPublish: api.retryPublish,
    publishNow: api.publishNow,
    getPostFormats: api.getPostFormats,
    get: api.get,
  },
  articlesApi: { schedule: api.articleSchedule, unschedule: api.articleUnschedule },
  publishingApi: { listConnections: vi.fn().mockResolvedValue({ items: [] }) },
  clientsApi: { get: vi.fn().mockResolvedValue({ id: "client-1", name: "Fernhill" }) },
  jobsApi: { get: vi.fn() },
  fetchAPI: api.connections,
}));

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh }) }));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));
const addToast = vi.fn();
const settleToasts = vi.fn();
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: unknown) => unknown) => selector({ addToast, settleToasts, showUpgradePrompt: vi.fn() }),
}));
vi.mock("@/lib/stores/useClientStore", () => ({ useClientStore: () => undefined }));
vi.mock("@/hooks/useSubscription", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useSubscription")>()),
  usePlanBlockedReason: () => null,
}));
vi.mock("@/components/campaigns/BlogEditor", () => ({ BlogEditor: () => null }));
vi.mock("@/components/campaigns/MediaTray", () => ({ MediaTray: () => null }));
/** What the page hands to the post cards. */
const editors = vi.hoisted(() => ({ props: {} as Record<string, unknown> }));
vi.mock("@/components/campaigns/SocialPostEditors", () => ({
  SocialPostEditors: (props: Record<string, unknown>) => {
    editors.props = props;
    return null;
  },
}));

// Local times on made-up days far ahead: "9:00 on 5 January".
const local = (day: number, hour = 9) => `2099-01-${String(day).padStart(2, "0")}T${String(hour).padStart(2, "0")}:00`;
const iso = (day: number, hour = 9) => new Date(2099, 0, day, hour).toISOString();
/** As the server writes it: UTC without a zone. */
const naive = (day: number, hour = 9) => iso(day, hour).replace(".000Z", "");
const words = (day: number, hour = 9) => formatDateTime(new Date(2099, 0, day, hour));

const leg = (platform: string, over: object = {}) => ({
  platform,
  post_format: "feed",
  available_formats: ["feed"],
  publish_ready: true,
  included: true,
  status: "pending",
  validation: { valid: true, messages: [] },
  ...over,
});

function campaign(over: Partial<Campaign> = {}): Campaign {
  return {
    id: "c1",
    client_id: "client-1",
    brain_dump: "notes",
    blog_html: "<h1>Pruning</h1><p>Text</p>",
    x_post: "x",
    linkedin_post: "l",
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    image_url: null,
    image_alt: null,
    status: "approved",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    campaign_type: "blog_full",
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "2026-07-01T10:00:00Z",
    generation_job_status: null,
    ...over,
  };
}

/** A Campaign with these times, as the detail response has it. */
function scheduled(runs: ScheduleRun[], over: Partial<Campaign> = {}): Campaign {
  return campaign({
    schedule_runs: runs,
    scheduled_at: runs[0]?.scheduled_at ?? null,
    scheduled_platforms: runs.flatMap((r) => r.platforms ?? []),
    publish_job: { id: "j", status: "scheduled", error_details: null, attempt_count: 0 } as Campaign["publish_job"],
    ...over,
  });
}
const run = (at: string, ...platforms: string[]): ScheduleRun => ({ scheduled_at: at, platforms });

let client: QueryClient;
/** What the server has: the Campaign the page was last given, unless a test says otherwise. */
let onServer: Campaign;
const page = (c: Campaign) => {
  onServer = c;
  return (
    <QueryClientProvider client={client}>
      <ApprovalGateClient campaign={c} />
    </QueryClientProvider>
  );
};
const bar = () => screen.getByRole("region", { name: "Publish" });
const chip = (name: string | RegExp) => within(bar()).getByRole("button", { name });
const press = (name: string | RegExp) => fireEvent.click(within(bar()).getByRole("button", { name }));
const headerButton = (name: string | RegExp) => within(screen.getByRole("banner")).getByRole("button", { name });
const field = (name: string) => within(bar()).getByLabelText(name, { selector: "input" }) as HTMLInputElement;
const type = (name: string, value: string) => fireEvent.change(field(name), { target: { value } });
const rowNames = () =>
  within(within(bar()).getByRole("list", { name: "Times" }))
    .getAllByRole("listitem")
    .map((li) => li.querySelector("label")?.textContent);
const differentTimes = () => within(bar()).getByRole("switch", { name: "Different times" });
const lines = () =>
  within(screen.getByRole("list", { name: "What goes out when" }))
    .getAllByRole("listitem")
    .map((li) => li.textContent?.replace(/\s+/g, " ").trim());

async function openSchedule(c = campaign()) {
  render(page(c));
  await waitFor(() => expect(chip("X Post")).toHaveAttribute("aria-pressed", "true"));
  press("Schedule");
}
async function openChangeTime(c: Campaign) {
  const view = render(page(c));
  fireEvent.click(headerButton(/^Change times?$/));
  await within(bar()).findByRole("button", { name: "LinkedIn Post" });
  return view;
}

beforeEach(() => {
  vi.clearAllMocks();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  api.connections.mockResolvedValue({
    items: ["x", "linkedin", "instagram"].map((platform) => ({ platform, connected: true })),
  });
  api.getPostFormats.mockResolvedValue({ posts: [leg("x"), leg("linkedin"), leg("instagram", { post_format: "reel" })] });
  api.schedule.mockResolvedValue({ job_id: "j", scheduled_at: iso(5) });
  api.scheduleRuns.mockResolvedValue({ job_id: "j", scheduled_at: iso(5), runs: [] });
  api.reschedule.mockResolvedValue({ job_id: "j", scheduled_at: iso(5) });
  api.publishHeadless.mockResolvedValue({ article_id: "a1", slug: "pruning", status: "scheduled" });
  api.articleUnschedule.mockResolvedValue({});
  api.articleSchedule.mockResolvedValue({});
  api.get.mockImplementation(async () => onServer);
});
afterEach(cleanup);

describe("Schedule", () => {
  it("opens with one time for everything, and one press sends it", async () => {
    await openSchedule();
    expect(differentTimes()).toHaveAttribute("aria-checked", "false");
    expect(within(bar()).queryByRole("list", { name: "Times" })).toBeNull();
    press("Tomorrow 9 AM");
    press("Schedule 4 platforms");
    await waitFor(() => expect(api.publishHeadless).toHaveBeenCalledTimes(1));
    const [, at, platforms, options] = api.schedule.mock.calls[0];
    expect(platforms).toEqual(["x", "linkedin", "instagram"]);
    expect(options).toEqual({ withBlog: true });
    expect(api.publishHeadless).toHaveBeenCalledWith("c1", at);
    expect(api.scheduleRuns).not.toHaveBeenCalled();
  });

  it("gives every ticked destination a row, the Blog too, filled with the time already typed", async () => {
    await openSchedule();
    press("Custom");
    type("Schedule date and time", local(5));
    fireEvent.click(differentTimes());
    expect(rowNames()).toEqual(["X Post", "LinkedIn Post", "Instagram Reel", "Blog"]);
    for (const name of ["X Post", "LinkedIn Post", "Instagram Reel", "Blog"]) expect(field(name)).toHaveValue(local(5));
    // The time zone is named once, and the one time field is gone.
    expect(within(bar()).getAllByText(/^Times are in /)).toHaveLength(1);
    expect(within(bar()).queryByLabelText("Schedule date and time")).toBeNull();
  });

  it("waits until every row has a time ahead, and each row says what is missing", async () => {
    await openSchedule();
    fireEvent.click(differentTimes());
    const confirm = () => chip("Schedule 4 platforms");
    expect(confirm()).toHaveAttribute("aria-disabled", "true");
    expect(field("X Post")).toHaveAccessibleDescription("Choose a time");
    expect(field("X Post")).not.toHaveAttribute("aria-invalid");
    type("X Post", "2020-01-01T09:00");
    expect(field("X Post")).toHaveAccessibleDescription("Choose a time in the future");
    expect(field("X Post")).toHaveAttribute("aria-invalid", "true");
    for (const [i, name] of ["X Post", "LinkedIn Post", "Instagram Reel", "Blog"].entries()) type(name, local(5 + i));
    expect(field("LinkedIn Post")).toHaveAccessibleDescription(words(6));
    expect(confirm()).not.toHaveAttribute("aria-disabled", "true");
  });

  it("takes a row away with its chip, and brings it back with its time", async () => {
    await openSchedule();
    fireEvent.click(differentTimes());
    type("LinkedIn Post", local(6));
    press("LinkedIn Post");
    expect(rowNames()).toEqual(["X Post", "Instagram Reel", "Blog"]);
    press("LinkedIn Post");
    expect(rowNames()).toEqual(["X Post", "LinkedIn Post", "Instagram Reel", "Blog"]);
    expect(field("LinkedIn Post")).toHaveValue(local(6));
  });

  it("scrolls a focused time out from under the pinned buttons", async () => {
    await openSchedule();
    fireEvent.click(differentTimes());
    const box = (top: number, bottom: number) => () => ({ top, bottom }) as DOMRect;
    bar().getBoundingClientRect = box(60, 760);
    bar().querySelector<HTMLElement>("[data-bar-pinned]")!.getBoundingClientRect = box(690, 760);
    field("Blog").getBoundingClientRect = box(700, 740);
    field("Blog").focus();
    expect(bar().scrollTop).toBe(740 + 32 - 690);
  });

  it("stays where it was scrolled to when a control in view takes the keyboard focus", async () => {
    await openSchedule();
    fireEvent.click(differentTimes());
    const box = (top: number, bottom: number) => () => ({ top, bottom }) as DOMRect;
    bar().getBoundingClientRect = box(60, 760);
    bar().querySelector<HTMLElement>("[data-bar-pinned]")!.getBoundingClientRect = box(690, 760);
    field("X Post").getBoundingClientRect = box(487, 531);
    bar().scrollTop = 112;
    fireEvent.scroll(bar());
    // The browser scrolls the bar back to its top before it reports the focus.
    bar().scrollTop = 0;
    field("X Post").focus();
    expect(bar().scrollTop).toBe(112);
  });

  it("offers the switch only when there is something to differ from", async () => {
    await openSchedule();
    for (const name of ["LinkedIn Post", "Instagram Reel", "Blog"]) press(name);
    expect(within(bar()).queryByRole("switch", { name: "Different times" })).toBeNull();
  });

  it("goes back to one time, keeps the rows for later, and lets a new time replace them", async () => {
    await openSchedule();
    fireEvent.click(differentTimes());
    type("X Post", local(7));
    type("LinkedIn Post", local(6));
    fireEvent.click(differentTimes());
    expect(within(bar()).getByText(`All 4 go out ${words(6)}`)).toBeInTheDocument();
    fireEvent.click(differentTimes());
    expect(field("X Post")).toHaveValue(local(7));
    fireEvent.click(differentTimes());
    press("Custom");
    type("Schedule date and time", local(9));
    fireEvent.click(differentTimes());
    expect(field("X Post")).toHaveValue(local(9));
  });

  it("sends each time with its posts, the same minute as one, and the Blog on its article", async () => {
    await openSchedule();
    fireEvent.click(differentTimes());
    type("X Post", local(6));
    type("LinkedIn Post", local(5));
    type("Instagram Reel", local(6));
    type("Blog", local(8));
    press("Schedule 4 platforms");
    await waitFor(() => expect(api.publishHeadless).toHaveBeenCalledWith("c1", iso(8)));
    expect(api.scheduleRuns).toHaveBeenCalledWith(
      "c1",
      [
        { scheduled_at: iso(5), platforms: ["linkedin"] },
        { scheduled_at: iso(6), platforms: ["x", "instagram"] },
      ],
      { withBlog: false },
    );
    await waitFor(() => expect(addToast).toHaveBeenCalledWith(`Scheduled. The first one goes out ${words(5)}.`, "success"));
    expect(refresh).toHaveBeenCalled();
  });

  it("keeps the posts scheduled when the Blog is refused, and says so", async () => {
    api.publishHeadless.mockRejectedValueOnce(new APIError("No.", "NO_CONTENT", 400));
    await openSchedule();
    fireEvent.click(differentTimes());
    for (const [i, name] of ["X Post", "LinkedIn Post", "Instagram Reel", "Blog"].entries()) type(name, local(5 + i));
    press("Schedule 4 platforms");
    await waitFor(() =>
      expect(addToast).toHaveBeenCalledWith("Posts scheduled. The Blog article could not be scheduled.", "error"),
    );
    expect(api.scheduleRuns).toHaveBeenCalledTimes(1);
    expect(addToast).toHaveBeenCalledTimes(1);
    expect(refresh).toHaveBeenCalled();
  });

  it("holds the panel while a ticked post is not ready", async () => {
    await openSchedule();
    press("Tomorrow 9 AM");
    expect(chip("Schedule 4 platforms")).not.toHaveAttribute("aria-disabled", "true");
    client.setQueryData(["campaign-post-formats", "c1"], {
      posts: [
        leg("x"),
        leg("linkedin", { publish_ready: false, validation: { valid: false, messages: ["Too long."] } }),
        leg("instagram", { post_format: "reel" }),
      ],
    });
    await waitFor(() => expect(chip("Schedule 3 platforms")).toHaveAttribute("aria-disabled", "true"));
    expect(within(bar()).getByText("1 post is not ready")).toBeInTheDocument();
  });
});

describe("a Campaign with several times", () => {
  const several = (over: Partial<Campaign> = {}) =>
    scheduled([run(naive(5), "x"), run(naive(6), "linkedin", "instagram")], {
      article_id: "a1",
      article_slug: "pruning",
      article_status: "hidden",
      article_scheduled_at: naive(7),
      ...over,
    });

  it("lists every time with its posts, in order, and names the zone once", async () => {
    render(page(several()));
    await screen.findByText("LinkedIn Post, Instagram Reel:");
    expect(lines()).toEqual([
      `X Post: Scheduled for ${words(5)}.`,
      `LinkedIn Post, Instagram Reel: Scheduled for ${words(6)}.`,
      `Blog: Scheduled for ${words(7)}.`,
    ]);
    expect(screen.getAllByText(/^Times are in /)).toHaveLength(1);
    // Nothing went out: the badge and the bar say it all.
    expect(screen.queryByText(/goes out next/)).toBeNull();
  });

  it("shows a Blog with the time of a post on the same line", async () => {
    render(page(several({ article_scheduled_at: naive(5) })));
    await screen.findByText("LinkedIn Post, Instagram Reel:");
    expect(lines()?.[0]).toBe(`X Post, Blog: Scheduled for ${words(5)}.`);
  });

  it("says what is out, what failed and what goes out next, in the bar and under the title", async () => {
    api.getPostFormats.mockResolvedValue({
      posts: [
        leg("x", { status: "published", published_at: "2026-07-02T10:00:00", permalink: "https://x.com/p/1" }),
        leg("linkedin", { status: "failed", publish_error: "LinkedIn said no." }),
        leg("instagram", { post_format: "reel" }),
      ],
    });
    render(
      page(
        scheduled([run(naive(6), "instagram")], {
          campaign_type: "social_only",
          published_platforms: ["x"],
          failed_platforms: ["linkedin"],
        }),
      ),
    );
    await waitFor(() => expect(lines()[1]).toMatch(/^LinkedIn Post:/));
    const [out, failed, next] = lines();
    expect(out).toMatch(/^X Post: Published .+\.\s*View live/);
    expect(within(bar()).getByRole("link", { name: /View live/ })).toHaveAttribute("href", "https://x.com/p/1");
    // One plain line; the card says why, and has the Retry.
    expect(failed).toBe("LinkedIn Post: Failed.");
    expect(next).toBe(`Instagram Reel: Scheduled for ${words(6)}.`);
    expect(
      screen.getByText(
        `The X post is published. The LinkedIn post failed. The Instagram post goes out next, ${words(6)}.`,
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("banner").querySelector("[data-family]")).toHaveTextContent(`Scheduled, ${words(6)}`);
  });

  it("folds the list on a phone to what is done and what goes out next, and opens it on request", async () => {
    render(
      page(
        scheduled([run(naive(5), "instagram"), run(naive(6), "threads")], {
          published_platforms: ["x"],
          failed_platforms: ["linkedin"],
        }),
      ),
    );
    await screen.findByText("Instagram Reel:");
    const short = bar().querySelector("[data-next-time]")!;
    expect(short).toHaveTextContent(`1 published.LinkedIn Post: Failed.Goes out next: Instagram Reel, ${words(5)}.`);
    const toggle = within(bar()).getByRole("button", { name: "All times" });
    const list = document.getElementById(toggle.getAttribute("aria-controls")!)!;
    expect(list).toHaveClass("max-md:hidden");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(list).not.toHaveClass("max-md:hidden");
  });

  it("offers Retry for a failed blog site while the others wait, without a made-up attempt", async () => {
    render(
      page(scheduled([run(naive(6), "x")], { failed_platforms: ["wordpress"], published_platforms: ["linkedin"] })),
    );
    // Said twice for the two widths: in the list, and above "All times" on a phone.
    const list = await screen.findByRole("list", { name: "What goes out when" });
    expect(within(list).getByRole("button", { name: "Retry WordPress" })).toBeInTheDocument();
    expect(screen.queryByText(/Attempt/)).toBeNull();
  });
});

describe("Change time", () => {
  const several = (over: Partial<Campaign> = {}) =>
    scheduled([run(naive(5), "x"), run(naive(6), "linkedin")], {
      article_id: "a1",
      article_slug: "pruning",
      article_status: "hidden",
      article_scheduled_at: naive(7),
      ...over,
    });

  it("opens the same rows with the current times, and what has no time yet unticked", async () => {
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post", "Blog"]));
    expect(field("X Post")).toHaveValue(local(5));
    expect(field("LinkedIn Post")).toHaveValue(local(6));
    expect(field("Blog")).toHaveValue(local(7));
    expect(chip("Instagram Reel")).toHaveAttribute("aria-pressed", "false");
    expect(headerButton("Change times")).toHaveAttribute("aria-expanded", "true");
    expect(document.activeElement).toHaveTextContent("Change times");
  });

  it("does not change a time while a change of a post is not saved", async () => {
    await openChangeTime(scheduled([run(naive(5), "x", "linkedin")], { campaign_type: "social_only" }));
    press("Custom");
    type("Schedule date and time", local(8));
    const unsaved = vi.spyOn(SaveTracker.prototype, "hasUnsaved").mockReturnValue(true);
    const flush = vi.spyOn(SaveTracker.prototype, "flushAll").mockResolvedValue(false);
    try {
      press("Save time");
      await waitFor(() => expect(addToast).toHaveBeenCalledWith("Some changes are not saved. Retry them first.", "error"));
      expect(api.scheduleRuns).not.toHaveBeenCalled();
    } finally {
      unsaved.mockRestore();
      flush.mockRestore();
    }
  });

  it("opens with one time while everything has the same, and changes it in two presses", async () => {
    await openChangeTime(scheduled([run(naive(5), "x", "linkedin")], { campaign_type: "social_only" }));
    expect(differentTimes()).toHaveAttribute("aria-checked", "false");
    await waitFor(() => expect(within(bar()).getByText(`Both go out ${words(5)}`)).toBeInTheDocument());
    press("Custom");
    type("Schedule date and time", local(8));
    press("Save time");
    await waitFor(() =>
      expect(api.scheduleRuns).toHaveBeenCalledWith("c1", [{ scheduled_at: iso(8), platforms: ["x", "linkedin"] }], {
        replace: true,
      }),
    );
    await waitFor(() => expect(addToast).toHaveBeenCalledWith("Time saved.", "success"));
    expect(api.publishHeadless).not.toHaveBeenCalled();
  });

  it("replaces the waiting times, and leaves a Blog that did not change alone", async () => {
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("X Post", local(8));
    press("Save times");
    await waitFor(() => expect(addToast).toHaveBeenCalledWith("Times saved.", "success"));
    expect(api.scheduleRuns).toHaveBeenCalledWith(
      "c1",
      [
        { scheduled_at: iso(6), platforms: ["linkedin"] },
        { scheduled_at: iso(8), platforms: ["x"] },
      ],
      { withBlog: false, replace: true },
    );
    expect(api.publishHeadless).not.toHaveBeenCalled();
    expect(refresh).toHaveBeenCalled();
    await waitFor(() => expect(headerButton("Change times")).toHaveAttribute("aria-expanded", "false"));
  });

  it("moves only the Blog when only its time changed", async () => {
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("Blog", local(9));
    press("Save times");
    await waitFor(() => expect(api.publishHeadless).toHaveBeenCalledWith("c1", iso(9)));
    expect(api.scheduleRuns).not.toHaveBeenCalled();
  });

  it("says what an unticked post loses, and takes the time of an unticked Blog away", async () => {
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    press("LinkedIn Post");
    expect(screen.getByText("LinkedIn Post loses its time and will not go out.")).toBeInTheDocument();
    press("Blog");
    expect(screen.getByText("LinkedIn Post and Blog lose their times and will not go out.")).toBeInTheDocument();
    press("Save time");
    await waitFor(() => expect(api.articleUnschedule).toHaveBeenCalledWith("a1"));
    expect(api.scheduleRuns).toHaveBeenCalledWith("c1", [{ scheduled_at: iso(5), platforms: ["x"] }], {
      withBlog: false,
      replace: true,
    });
  });

  it("keeps only the Blog when every post is unticked", async () => {
    api.cancelSchedule.mockResolvedValueOnce({ campaign_id: "c1", status: "approved" });
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    press("X Post");
    press("LinkedIn Post");
    press("Save time");
    await waitFor(() => expect(api.publishHeadless).toHaveBeenCalledWith("c1", iso(7)));
    expect(api.cancelSchedule).toHaveBeenCalledWith("c1");
    expect(api.scheduleRuns).not.toHaveBeenCalled();
  });

  it("shows a refusal at the row of the post it names, keeps the panel, and lets go when the time changes", async () => {
    api.scheduleRuns.mockRejectedValueOnce(
      new APIError("The LinkedIn post is already published, so it cannot be scheduled.", "ALREADY_PUBLISHED", 409, {
        platforms: ["linkedin"],
      }),
    );
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("X Post", local(8));
    press("Save times");
    await waitFor(() =>
      expect(field("LinkedIn Post")).toHaveAccessibleDescription(
        "The LinkedIn post is already published, so it cannot be scheduled.",
      ),
    );
    await waitFor(() => expect(field("LinkedIn Post")).toHaveFocus());
    expect(field("X Post")).toHaveValue(local(8));
    expect(addToast).not.toHaveBeenCalled();
    // The page shows what is true now.
    expect(refresh).toHaveBeenCalled();
    type("LinkedIn Post", local(9));
    expect(field("LinkedIn Post")).toHaveAccessibleDescription(words(9));
  });

  it("says a refusal in the panel when the post has no row", async () => {
    api.scheduleRuns.mockRejectedValueOnce(
      new APIError("X is not connected. Connect X, or leave it out.", "PLATFORM_NOT_CONNECTED", 422, { platforms: ["x"] }),
    );
    await openChangeTime(scheduled([run(naive(5), "x", "linkedin")], { campaign_type: "social_only" }));
    press("Tomorrow 1 PM");
    press("Save time");
    expect(await within(bar()).findByRole("alert")).toHaveTextContent("X is not connected. Connect X, or leave it out.");
  });

  it("says what became of the posts when it is too late", async () => {
    api.scheduleRuns.mockRejectedValueOnce(new APIError("This scheduled publish has already started.", "PUBLISH_IN_PROGRESS", 409));
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("X Post", local(8));
    api.get.mockResolvedValueOnce(onServer).mockResolvedValueOnce(campaign({ status: "published" }));
    press("Save times");
    await waitFor(() =>
      expect(addToast).toHaveBeenCalledWith(
        "Too late to change the times. This Campaign is already published.",
        "info",
      ),
    );
  });

  it("keeps the new times of the posts when the Blog is refused, and says so", async () => {
    api.publishHeadless.mockRejectedValueOnce(new APIError("The Blog is empty.", "NO_CONTENT", 400));
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("X Post", local(8));
    type("Blog", local(9));
    press("Save times");
    await waitFor(() =>
      expect(addToast).toHaveBeenCalledWith(
        "The post times are saved. The Blog time is not. Press Change times to try again.",
        "error",
      ),
    );
  });

  it("drops what was typed on Cancel", async () => {
    await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("X Post", local(8));
    press("Cancel");
    expect(within(bar()).queryByRole("switch")).toBeNull();
    fireEvent.click(headerButton("Change times"));
    await waitFor(() => expect(field("X Post")).toHaveValue(local(5)));
  });

  it("follows the server while it is open: a post that went out loses its row", async () => {
    const { rerender } = await openChangeTime(several());
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("Blog", local(9));
    client.setQueryData(["campaign-post-formats", "c1"], {
      posts: [leg("x", { status: "published" }), leg("linkedin"), leg("instagram", { post_format: "reel" })],
    });
    rerender(
      page(several({ schedule_runs: [run(naive(6), "linkedin")], scheduled_at: naive(6), published_platforms: ["x"] })),
    );
    await waitFor(() => expect(rowNames()).toEqual(["LinkedIn Post", "Blog"]));
    expect(field("Blog")).toHaveValue(local(9));
    expect(chip("X Post, already published")).toHaveAttribute("aria-disabled", "true");
  });
});

describe("what has no time yet", () => {
  const postsOnly = (over: Partial<Campaign> = {}) =>
    scheduled([run(naive(5), "x", "linkedin", "instagram")], { with_blog: false, ...over });

  it("is named in the bar, and the Blog gets a time from there", async () => {
    render(page(postsOnly()));
    expect(await screen.findByText(/^No time yet: Blog\./)).toBeInTheDocument();
    press("Add a time");
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post", "Instagram Reel", "Blog"]));
    type("Blog", local(8));
    press("Save times");
    await waitFor(() => expect(api.publishHeadless).toHaveBeenCalledWith("c1", iso(8)));
    // The posts did not change, so they are not sent again.
    expect(api.scheduleRuns).not.toHaveBeenCalled();
  });

  it("gives a platform its first time next to the ones that wait", async () => {
    render(page(scheduled([run(naive(5), "x")], { campaign_type: "social_only" })));
    expect(await screen.findByText(/^No time yet: LinkedIn Post, Instagram Reel\./)).toBeInTheDocument();
    press("Add a time");
    await within(bar()).findByRole("button", { name: "Cancel" });
    // Several: nothing is ticked for the person.
    expect(chip("LinkedIn Post")).toHaveAttribute("aria-pressed", "false");
    // Its time is its own from the start, so it cannot move the others.
    press("LinkedIn Post");
    expect(differentTimes()).toHaveAttribute("aria-checked", "true");
    type("LinkedIn Post", local(8));
    press("Save times");
    await waitFor(() =>
      expect(api.scheduleRuns).toHaveBeenCalledWith(
        "c1",
        [
          { scheduled_at: iso(5), platforms: ["x"] },
          { scheduled_at: iso(8), platforms: ["linkedin"] },
        ],
        { replace: true },
      ),
    );
  });

  it("does not tick a Blog somebody unscheduled when the times are changed", async () => {
    await openChangeTime(
      postsOnly({ article_id: "a1", article_status: "hidden", article_unscheduled_reason: "by_hand" }),
    );
    await waitFor(() => expect(chip("Blog")).toHaveAttribute("aria-pressed", "false"));
    expect(screen.getByText(/The Blog was unscheduled, so it stays hidden/)).toBeInTheDocument();
  });

  it("changes a Blog that is scheduled alone in the same panel, and offers the posts", async () => {
    render(
      page(campaign({ article_id: "a1", article_slug: "p", article_status: "hidden", article_scheduled_at: naive(7) })),
    );
    fireEvent.click(headerButton("Change Blog time"));
    await waitFor(() => expect(chip("Blog")).toHaveAttribute("aria-pressed", "true"));
    expect(chip("X Post")).toHaveAttribute("aria-pressed", "false");
    press("X Post");
    fireEvent.click(differentTimes());
    type("X Post", local(5));
    press("Save times");
    await waitFor(() =>
      expect(api.scheduleRuns).toHaveBeenCalledWith("c1", [{ scheduled_at: iso(5), platforms: ["x"] }], { withBlog: false }),
    );
  });
});

describe("Unschedule", () => {
  it("asks once when part is out, names it, and shows the status the server gives", async () => {
    api.cancelSchedule.mockResolvedValueOnce({ campaign_id: "c1", status: "partially_published" });
    render(page(scheduled([run(naive(6), "instagram")], { published_platforms: ["linkedin", "x"] })));
    fireEvent.click(headerButton("Unschedule"));
    const dialog = await screen.findByRole("dialog", { name: "Unschedule the rest?" });
    await waitFor(() =>
      expect(dialog).toHaveTextContent(
        "The LinkedIn and X posts stay published. Instagram Reel loses its time and will not go out.",
      ),
    );
    expect(api.cancelSchedule).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Unschedule the rest" }));
    await waitFor(() => expect(api.cancelSchedule).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByRole("banner").querySelector("[data-family]")).toHaveTextContent("Partly published"),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("asks nothing while nothing is out", async () => {
    api.cancelSchedule.mockResolvedValueOnce({ campaign_id: "c1", status: "approved" });
    render(page(scheduled([run(naive(5), "x"), run(naive(6), "linkedin")])));
    fireEvent.click(headerButton("Unschedule"));
    await waitFor(() => expect(api.cancelSchedule).toHaveBeenCalledWith("c1"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

/** Everything on one day, or two, without an article. */
const social = (runs: ScheduleRun[], over: Partial<Campaign> = {}) =>
  scheduled(runs, { campaign_type: "social_only", blog_html: null, ...over });
const openJob = { id: "j2", status: "in_progress", error_details: null, attempt_count: 1 } as Campaign["publish_job"];
const bodyOf = (el: HTMLElement) => el.textContent?.replace(/\s+/g, " ").trim();

describe("a post goes out while the times are open", () => {
  const before = () => social([run(naive(5), "x"), run(naive(6), "linkedin")]);
  const during = (over: Partial<Campaign> = {}) =>
    social([run(naive(6), "linkedin")], { publish_job: openJob, publishing_platforms: ["x"], ...over });
  const after = () => social([run(naive(6), "linkedin")], { published_platforms: ["x"] });

  it("keeps the panel and the typed time through scheduled, publishing and scheduled again", async () => {
    const { rerender } = await openChangeTime(before());
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post"]));
    type("LinkedIn Post", local(9));

    rerender(page(during()));
    await waitFor(() => expect(rowNames()).toEqual(["LinkedIn Post"]));
    expect(chip("X Post, publishing")).toHaveAttribute("aria-disabled", "true");
    expect(field("LinkedIn Post")).toHaveValue(local(9));

    api.getPostFormats.mockResolvedValue({ posts: [leg("x", { status: "published" }), leg("linkedin")] });
    rerender(page(after()));
    await waitFor(() => expect(chip("X Post, already published")).toBeInTheDocument());
    // One post is left, and it is still the row that was typed in.
    expect(rowNames()).toEqual(["LinkedIn Post"]);
    expect(field("LinkedIn Post")).toHaveValue(local(9));

    press("Save time");
    await waitFor(() =>
      expect(api.scheduleRuns).toHaveBeenCalledWith("c1", [{ scheduled_at: iso(9), platforms: ["linkedin"] }], {
        replace: true,
      }),
    );
    await waitFor(() => expect(addToast).toHaveBeenCalledWith("Time saved.", "success"));
  });

  it.each([undefined, []])("knows what is being sent when the server does not name it: %j", async (publishing_platforms) => {
    const { rerender } = await openChangeTime(before());
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    type("LinkedIn Post", local(9));
    rerender(page(during({ publishing_platforms })));
    await waitFor(() => expect(rowNames()).toEqual(["LinkedIn Post"]));
    expect(chip("X Post, publishing")).toBeInTheDocument();
    expect(field("LinkedIn Post")).toHaveValue(local(9));
  });

  it("says that a post went out when the server refuses it, and saves the rest without it", async () => {
    api.scheduleRuns.mockRejectedValueOnce(
      new APIError("The LinkedIn post is being published right now.", "PUBLISH_IN_PROGRESS", 409, { platforms: ["linkedin"] }),
    );
    await openChangeTime(social([run(naive(5), "linkedin"), run(naive(6), "x", "instagram")]));
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("X Post", local(8));
    press("Save times");
    expect(await within(bar()).findByRole("alert")).toHaveTextContent(
      "LinkedIn Post is going out now, so its time stays. Nothing is saved yet. Press Save times to save the rest.",
    );
    expect(rowNames()).toEqual(["X Post", "Instagram Reel"]);
    expect(chip("LinkedIn Post, publishing")).toBeInTheDocument();
    expect(addToast).not.toHaveBeenCalled();

    onServer = { ...onServer, schedule_runs: [run(naive(6), "x", "instagram")], publishing_platforms: ["linkedin"] };
    press("Save times");
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalledTimes(2));
    expect(api.scheduleRuns.mock.calls[1]).toEqual([
      "c1",
      [
        { scheduled_at: iso(6), platforms: ["instagram"] },
        { scheduled_at: iso(8), platforms: ["x"] },
      ],
      { replace: true },
    ]);
  });

  it("lists what is being sent, not as a post without a time", async () => {
    render(page(during()));
    await waitFor(() => expect(lines()[0]).toBe("X Post: Publishing now."));
    expect(lines()[1]).toBe(`LinkedIn Post: Scheduled for ${words(6)}.`);
    // Instagram has none; X is on its way.
    expect(screen.getByText(/^No time yet:/)).toHaveTextContent(/^No time yet: Instagram Reel\./);
  });

  it.each([undefined, []])("names no post without a time while nobody says what is being sent: %j", async (publishing_platforms) => {
    render(page(during({ publishing_platforms })));
    await waitFor(() => expect(lines()).toContain(`LinkedIn Post: Scheduled for ${words(6)}.`));
    await waitFor(() => expect(api.getPostFormats).toHaveBeenCalled());
    expect(screen.queryByText(/^No time yet:/)).toBeNull();
  });

  it("still reads Publishing when new times were saved meanwhile and the newest job waits", async () => {
    const waiting = { id: "j3", status: "scheduled", error_details: null, attempt_count: 0 } as Campaign["publish_job"];
    render(page(during({ publish_job: waiting })));
    await waitFor(() => expect(lines()[0]).toBe("X Post: Publishing now."));
    expect(screen.getByRole("banner").querySelector("[data-family]")).toHaveTextContent("Publishing");
    fireEvent.click(headerButton("Unschedule"));
    expect(await screen.findByRole("dialog")).toHaveTextContent("X Post is being sent now and cannot be stopped.");
  });

  it("still offers Unschedule for what waits, and says what cannot be stopped", async () => {
    api.cancelSchedule.mockResolvedValueOnce({ campaign_id: "c1", status: "approved", publishing: true });
    render(page(during()));
    expect(headerButton("Change time")).toBeInTheDocument();
    fireEvent.click(headerButton("Unschedule"));
    const dialog = await screen.findByRole("dialog", { name: "Unschedule the rest?" });
    expect(dialog).toHaveTextContent("X Post is being sent now and cannot be stopped.");
    expect(dialog).toHaveTextContent("LinkedIn Post loses its time and will not go out.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Unschedule the rest" }));
    await waitFor(() => expect(api.cancelSchedule).toHaveBeenCalledWith("c1"));
    await waitFor(() =>
      expect(addToast).toHaveBeenCalledWith(
        "A post is being sent now and cannot be stopped. Everything else is unscheduled.",
        "info",
      ),
    );
  });
});

describe("saving never says more than it did", () => {
  const two = (over: Partial<Campaign> = {}) => social([run(naive(5), "x"), run(naive(6), "linkedin")], over);

  it("says that there was nothing to save", async () => {
    await openChangeTime(two());
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    press("Save times");
    await waitFor(() => expect(addToast).toHaveBeenCalledWith("Nothing to save.", "info"));
    expect(addToast).toHaveBeenCalledTimes(1);
    expect(api.scheduleRuns).not.toHaveBeenCalled();
    expect(headerButton("Change times")).toHaveAttribute("aria-expanded", "false");
  });

  it("stops when somebody else changed the times, shows theirs and keeps what was typed", async () => {
    await openChangeTime(two());
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    type("LinkedIn Post", local(9));
    onServer = two({ schedule_runs: [run(naive(5), "x"), run(naive(7), "linkedin")] });
    press("Save times");
    const alert = await within(bar()).findByRole("alert");
    expect(alert).toHaveTextContent(
      `The times were changed somewhere else. LinkedIn Post is now set for ${words(7)}. ` +
        "Nothing of yours is saved yet. Press Save times to use the times above.",
    );
    // Only what differs is named.
    expect(alert).not.toHaveTextContent("X Post");
    expect(api.scheduleRuns).not.toHaveBeenCalled();
    expect(field("LinkedIn Post")).toHaveValue(local(9));

    press("Save times");
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalledTimes(1));
    expect(api.scheduleRuns.mock.calls[0][1]).toEqual([
      { scheduled_at: iso(5), platforms: ["x"] },
      { scheduled_at: iso(9), platforms: ["linkedin"] },
    ]);
  });

  it("locks the header while the bar saves", async () => {
    let answer: (value: unknown) => void = () => {};
    api.scheduleRuns.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    await openChangeTime(two());
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    type("X Post", local(8));
    press("Save times");
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalled());
    expect(headerButton("Change times")).toBeDisabled();
    expect(headerButton("Unschedule")).toBeDisabled();
    answer({ job_id: "j", scheduled_at: iso(6), runs: [] });
    await waitFor(() => expect(headerButton("Unschedule")).toBeEnabled());
  });

  it("locks the bar while the header unschedules", async () => {
    api.cancelSchedule.mockReturnValueOnce(new Promise(() => {}));
    await openChangeTime(two());
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    type("X Post", local(8));
    fireEvent.click(headerButton("Unschedule"));
    await waitFor(() => expect(chip("Save times")).toBeDisabled());
    expect(field("X Post")).toBeDisabled();
  });

  it("does not open again by itself after the Campaign was away for review", async () => {
    const { rerender } = await openChangeTime(two());
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    rerender(page(two({ status: "pending_approval" })));
    expect(screen.queryByRole("list", { name: "Times" })).toBeNull();
    rerender(page(two()));
    await waitFor(() => expect(headerButton("Change times")).toHaveAttribute("aria-expanded", "false"));
    expect(screen.queryByRole("list", { name: "Times" })).toBeNull();
  });

  it("shows what is true now when the Campaign cannot be scheduled any more", async () => {
    api.schedule.mockRejectedValueOnce(
      new APIError("This Campaign is not approved.", "INVALID_STATUS_TRANSITION", 400),
    );
    await openSchedule(campaign({ campaign_type: "social_only" }));
    press("Tomorrow 9 AM");
    press("Schedule 3 platforms");
    await waitFor(() => expect(addToast).toHaveBeenCalledWith("This Campaign is not approved.", "error"));
    expect(refresh).toHaveBeenCalled();
    expect(within(bar()).queryByText("Tomorrow 9 AM")).toBeNull();
  });
});

describe("the Blog", () => {
  const article = { article_id: "a1", article_slug: "pruning", article_status: "hidden" as const };
  const both = (over: Partial<Campaign> = {}) => scheduled([run(naive(5), "x"), run(naive(6), "linkedin")], over);

  it("is left as the server has it when nobody chose: a change of a post does not mention it", async () => {
    await openChangeTime(both());
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post"]));
    expect(
      screen.getByText("The Blog keeps its current setting. Tick it to give it its own time."),
    ).toBeInTheDocument();
    type("X Post", local(8));
    press("Save times");
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalled());
    expect(api.scheduleRuns.mock.calls[0][2]).toEqual({ replace: true });
  });

  it("is not called a Blog without a time while nobody knows", async () => {
    render(page(scheduled([run(naive(5), "x", "linkedin", "instagram")])));
    await screen.findByRole("list", { name: "What goes out when" });
    await waitFor(() => expect(api.getPostFormats).toHaveBeenCalled());
    expect(screen.queryByText(/^No time yet:/)).toBeNull();
  });

  it("stands on the first post's line and is ticked when it goes live with it", async () => {
    render(page(both({ with_blog: true })));
    await waitFor(() =>
      expect(lines()).toEqual([
        `X Post: Scheduled for ${words(5)}. The Blog goes live with it.`,
        `LinkedIn Post: Scheduled for ${words(6)}.`,
      ]),
    );
    expect(screen.queryByText(/No time yet:.*Blog/)).toBeNull();
    fireEvent.click(headerButton("Change times"));
    await waitFor(() => expect(chip("Blog")).toHaveAttribute("aria-pressed", "true"));
    expect(field("Blog")).toHaveValue("");
    expect(field("Blog")).toHaveAccessibleDescription(
      "Goes live with the first post. Choose a time to give it its own.",
    );
    // Moving a post leaves that alone; unticking the Blog says so and tells the server.
    type("X Post", local(8));
    press("Blog");
    expect(screen.getByText("The Blog does not go live with the posts any more. It stays hidden.")).toBeInTheDocument();
    press("Save times");
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalled());
    expect(api.scheduleRuns.mock.calls[0][2]).toEqual({ withBlog: false, replace: true });
    expect(api.publishHeadless).not.toHaveBeenCalled();
  });

  it("cannot be changed by saving before the accounts are known", async () => {
    api.connections.mockReturnValue(new Promise(() => {}));
    render(page(both({ ...article, article_unscheduled_reason: "by_hand" })));
    fireEvent.click(headerButton("Change times"));
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post"]));
    type("X Post", local(8));
    expect(chip("Save times")).toHaveAttribute("aria-disabled", "true");
    expect(within(bar()).getByText("Loading your connected accounts")).toBeInTheDocument();
    press("Save times");
    expect(api.scheduleRuns).not.toHaveBeenCalled();
  });

  it("cannot be changed by saving when the accounts did not load, and Retry loads them", async () => {
    api.connections.mockRejectedValueOnce(new Error("offline"));
    render(page(both({ ...article, article_unscheduled_reason: "by_hand" })));
    fireEvent.click(headerButton("Change times"));
    expect(await within(bar()).findByText("Your connected accounts did not load")).toBeInTheDocument();
    expect(chip("Save times")).toHaveAttribute("aria-disabled", "true");
    press("Retry");
    await waitFor(() => expect(chip("Blog")).toHaveAttribute("aria-pressed", "false"));
    expect(chip("Save times")).not.toHaveAttribute("aria-disabled", "true");
  });

  it("with its own time does not go live with posts scheduled later", async () => {
    render(page(campaign({ ...article, article_scheduled_at: naive(7) })));
    await waitFor(() => expect(chip("X Post")).toHaveAttribute("aria-pressed", "true"));
    press("Schedule");
    press("Tomorrow 9 AM");
    press("Schedule 3 platforms");
    await waitFor(() => expect(api.schedule).toHaveBeenCalled());
    expect(api.schedule.mock.calls[0][3]).toEqual({ withBlog: false });
    expect(api.publishHeadless).not.toHaveBeenCalled();
  });

  it("keeps its own time when the server moved it along with a post of the same minute", async () => {
    // Seconds apart: the same minute for the server.
    const blogAt = new Date(2099, 0, 5, 9, 0, 20).toISOString();
    await openChangeTime(both({ ...article, article_scheduled_at: blogAt }));
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post", "Blog"]));
    type("X Post", local(8));
    press("Save times");
    await waitFor(() => expect(api.publishHeadless).toHaveBeenCalledWith("c1", blogAt));
  });

  it("is not told apart by seconds: the same minute is nothing to save", async () => {
    const blogAt = new Date(2099, 0, 5, 9, 0, 20).toISOString();
    await openChangeTime(both({ ...article, article_scheduled_at: blogAt }));
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    press("Save times");
    await waitFor(() => expect(addToast).toHaveBeenCalledWith("Nothing to save.", "info"));
    expect(api.publishHeadless).not.toHaveBeenCalled();
  });

  const keepOnlyTheBlog = async () => {
    await openChangeTime(both({ ...article, article_scheduled_at: naive(7) }));
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    press("X Post");
    press("LinkedIn Post");
    press("Save time");
    await waitFor(() => expect(addToast).toHaveBeenCalledTimes(1));
    return addToast.mock.calls[0];
  };

  it("lost its time when the posts are unscheduled and it is refused: that is said", async () => {
    api.cancelSchedule.mockResolvedValueOnce({ campaign_id: "c1", status: "approved" });
    api.publishHeadless.mockRejectedValueOnce(new APIError("No.", "INTERNAL", 500));
    expect(await keepOnlyTheBlog()).toEqual([
      "The posts are unscheduled. The Blog lost its time too. Choose it again.",
      "error",
    ]);
  });

  it("keeps its time while a post that is being sent cannot be stopped", async () => {
    api.cancelSchedule.mockResolvedValueOnce({ campaign_id: "c1", status: "approved", publishing: true });
    expect(await keepOnlyTheBlog()).toEqual([
      "A post is being sent now and cannot be stopped. The other posts are unscheduled, and the Blog keeps its time.",
      "info",
    ]);
    expect(api.publishHeadless).toHaveBeenCalledWith("c1", iso(7));
  });
});

describe("WordPress.com", () => {
  beforeEach(() => {
    api.connections.mockResolvedValue({
      items: [
        { platform: "x", connected: true },
        { platform: "wordpress", connected_via: "wordpress-com", connected: true },
      ],
    });
    api.getPostFormats.mockResolvedValue({ posts: [leg("x")] });
  });

  it("is published under its own name", async () => {
    api.publishNow.mockResolvedValueOnce({ job_id: "j" });
    render(page(campaign()));
    await waitFor(() => expect(chip("WordPress.com")).toHaveAttribute("aria-pressed", "true"));
    await waitFor(() => expect(chip("Publish now")).not.toHaveAttribute("aria-disabled", "true"));
    press("Publish now");
    await waitFor(() =>
      expect(api.publishNow).toHaveBeenCalledWith("c1", ["x", "wordpress-com"], { withBlog: true }),
    );
  });

  it("is scheduled under its own name", async () => {
    render(page(campaign()));
    await waitFor(() => expect(chip("WordPress.com")).toHaveAttribute("aria-pressed", "true"));
    await waitFor(() => expect(chip("Schedule")).not.toHaveAttribute("aria-disabled", "true"));
    press("Schedule");
    press("Tomorrow 9 AM");
    press("Schedule 3 platforms");
    await waitFor(() => expect(api.schedule).toHaveBeenCalled());
    expect(api.schedule.mock.calls[0][2]).toEqual(["x", "wordpress-com"]);
  });

  it("is connected when its time is changed", async () => {
    render(page(scheduled([run(naive(5), "x"), run(naive(6), "wordpress-com")], { with_blog: false })));
    fireEvent.click(headerButton("Change times"));
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "WordPress.com"]));
    await waitFor(() => expect(chip("Save times")).not.toHaveAttribute("aria-disabled", "true"));
    expect(within(bar()).queryByText(/not connected|not ready/)).toBeNull();
    type("WordPress.com", local(8));
    press("Save times");
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalled());
    expect(api.scheduleRuns.mock.calls[0][1]).toEqual([
      { scheduled_at: iso(5), platforms: ["x"] },
      { scheduled_at: iso(8), platforms: ["wordpress-com"] },
    ]);
  });

  it("is retried under its own name", async () => {
    api.retryPublish.mockResolvedValueOnce({ job_id: "j" });
    render(page(scheduled([run(naive(6), "x")], { failed_platforms: ["wordpress-com"], with_blog: false })));
    const list = await screen.findByRole("list", { name: "What goes out when" });
    // Never a second time as a post that has no time yet.
    await waitFor(() => expect(api.connections).toHaveBeenCalled());
    fireEvent.click(await within(list).findByRole("button", { name: "Retry WordPress.com" }));
    await waitFor(() => expect(api.retryPublish).toHaveBeenCalled());
    expect(api.retryPublish.mock.calls[0].slice(0, 2)).toEqual(["c1", "wordpress-com"]);
    expect(screen.queryByText(/No time yet:.*WordPress/)).toBeNull();
  });
});

describe("words and controls", () => {
  it("names the platform on every chip and row, with the account next to it", async () => {
    api.connections.mockResolvedValue({
      items: [
        { platform: "x", connected: true },
        { platform: "instagram", connected: true, account_identifier: "fernhill" },
      ],
    });
    render(page(social([run(naive(5), "x"), run(naive(6), "instagram")])));
    fireEvent.click(headerButton("Change times"));
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "Instagram Reel@fernhill"]));
    expect(chip("Instagram Reel @fernhill")).toHaveAttribute("aria-pressed", "true");
  });

  it("hides Schedule and Publish now while the panel is open, and Cancel brings them back", async () => {
    await openSchedule();
    expect(within(bar()).queryByRole("button", { name: "Publish now" })).toBeNull();
    expect(within(bar()).queryByRole("button", { name: "Schedule" })).toBeNull();
    expect(within(bar()).getByRole("group", { name: "Schedule" })).toBeInTheDocument();
    press("Cancel");
    expect(chip("Schedule")).toBeInTheDocument();
    expect(chip("Publish now")).toBeInTheDocument();
  });

  it("says who goes out together under the one time", async () => {
    await openSchedule();
    press("Custom");
    type("Schedule date and time", local(5));
    expect(within(bar()).getByText(`All 4 go out ${words(5)}`)).toBeInTheDocument();
    press("Blog");
    press("Instagram Reel");
    expect(within(bar()).getByText(`Both go out ${words(5)}`)).toBeInTheDocument();
    press("LinkedIn Post");
    expect(within(bar()).getByText(`X Post goes out ${words(5)}`)).toBeInTheDocument();
  });

  it("names the post that needs a time", async () => {
    await openChangeTime(social([run(naive(5), "x"), run(naive(6), "linkedin")]));
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    type("LinkedIn Post", "2020-01-01T09:00");
    expect(within(bar()).getByText("LinkedIn Post needs a time in the future")).toBeInTheDocument();
    type("LinkedIn Post", "");
    expect(within(bar()).getByText("LinkedIn Post needs a time")).toBeInTheDocument();
  });

  it("writes one time in the same form as several", async () => {
    render(page(social([run(naive(5), "x", "linkedin", "instagram")])));
    await waitFor(() =>
      expect(lines()).toEqual([`X Post, LinkedIn Post, Instagram Reel: Scheduled for ${words(5)}.`]),
    );
    expect(headerButton("Change time")).toBeInTheDocument();
  });

  it("leads from a failure to the post that says what happened", async () => {
    const failed = leg("linkedin", { status: "failed", publish_error: "LinkedIn said no." });
    api.getPostFormats.mockResolvedValue({ posts: [leg("x"), failed] });
    render(
      page(social([run(naive(5), "x"), run(naive(6), "instagram")], { failed_platforms: ["linkedin"] })),
    );
    await waitFor(() => expect(lines()[0]).toMatch(/^LinkedIn Post: Failed\./));
    // Also above "All times" on a phone, in the colour of a failure.
    const short = bar().querySelector<HTMLElement>("[data-next-time]")!;
    expect(bodyOf(short)).toMatch(/LinkedIn Post: Failed\./);
    expect(within(short).getByText("LinkedIn Post:").parentElement).toHaveClass("text-danger");
    expect(within(bar()).queryByText(/Go to LinkedIn post/)).toBeNull();
  });

  it("opens the times from Add a time also when the other time has passed", async () => {
    const past = "2020-01-01T09:00:00";
    render(page(social([run(past, "x")])));
    await waitFor(() => expect(lines()[0]).toMatch(/^X Post: Was due .+ and has not gone out yet\.$/));
    press("Add a time");
    await waitFor(() => expect(within(bar()).getByRole("list", { name: "Times" })).toBeInTheDocument());
    // A passed time is no choice: the row starts empty.
    expect(field("X Post")).toHaveValue("");
  });
});

describe("the state changed under the open panel", () => {
  const article = { article_id: "a1", article_slug: "pruning", article_status: "hidden" as const };
  const two = (over: Partial<Campaign> = {}) => social([run(naive(5), "x"), run(naive(6), "linkedin")], over);
  const blogged = (over: Partial<Campaign> = {}) => scheduled([run(naive(5), "x"), run(naive(6), "linkedin")], over);
  const toasts = () => addToast.mock.calls.map(([text]) => text);
  const opener = () => headerButton(/^Change /);

  describe("nothing waits any more when it is saved", () => {
    it("says that the only post is going out, and that nothing is saved", async () => {
      await openChangeTime(social([run(naive(5), "linkedin")]));
      press("Custom");
      type("Schedule date and time", local(9));
      onServer = social([], { publish_job: openJob, publishing_platforms: ["linkedin"] });
      press("Save time");
      await waitFor(() =>
        expect(toasts()).toEqual(["LinkedIn Post is going out now, so its time stays. Nothing of yours is saved."]),
      );
      expect(api.scheduleRuns).not.toHaveBeenCalled();
      expect(opener()).toHaveAttribute("aria-expanded", "false");
      expect(refresh).toHaveBeenCalled();
    });

    it("says that the posts were unscheduled somewhere else, and that nothing is saved", async () => {
      await openChangeTime(two());
      await waitFor(() => expect(rowNames()).toHaveLength(2));
      type("X Post", local(9));
      onServer = campaign({ campaign_type: "social_only", blog_html: null });
      press("Save times");
      await waitFor(() =>
        expect(toasts()).toEqual([
          "X Post and LinkedIn Post were unscheduled somewhere else. Nothing of yours is saved.",
        ]),
      );
      expect(api.scheduleRuns).not.toHaveBeenCalled();
      expect(refresh).toHaveBeenCalled();
    });

    it("says it too when the page finds out before the save", async () => {
      const { rerender } = await openChangeTime(two());
      await waitFor(() => expect(rowNames()).toHaveLength(2));
      type("X Post", local(9));
      rerender(page(campaign({ campaign_type: "social_only", blog_html: null })));
      await waitFor(() =>
        expect(toasts()).toEqual([
          "X Post and LinkedIn Post were unscheduled somewhere else. What you typed is not saved.",
        ]),
      );
    });

    it("says nothing when nothing was typed, or when the person unscheduled it here", async () => {
      const { rerender } = await openChangeTime(two());
      await waitFor(() => expect(rowNames()).toHaveLength(2));
      rerender(page(campaign({ campaign_type: "social_only", blog_html: null })));
      await waitFor(() => expect(screen.queryByRole("list", { name: "Times" })).toBeNull());
      expect(addToast).not.toHaveBeenCalled();
      cleanup();

      api.cancelSchedule.mockResolvedValueOnce({ campaign_id: "c1", status: "approved" });
      await openChangeTime(two());
      await waitFor(() => expect(rowNames()).toHaveLength(2));
      type("X Post", local(9));
      onServer = two();
      fireEvent.click(headerButton("Unschedule"));
      await waitFor(() => expect(screen.queryByRole("list", { name: "Times" })).toBeNull());
      expect(addToast).not.toHaveBeenCalled();
    });
  });

  describe("the Blog went live since the last look", () => {
    const own = () => blogged({ ...article, article_scheduled_at: naive(7) });
    const live = () => blogged({ ...article, article_status: "published", article_scheduled_at: null });

    it("saves the posts, sends no Blog time, and says that the Blog is live when it was touched", async () => {
      await openChangeTime(own());
      await waitFor(() => expect(rowNames()).toHaveLength(3));
      type("X Post", local(8));
      type("Blog", local(9));
      onServer = live();
      press("Save times");
      await waitFor(() => expect(toasts()).toEqual(["The post times are saved. The Blog is live already."]));
      expect(api.scheduleRuns.mock.calls[0][2]).toEqual({ replace: true });
      expect(api.publishHeadless).not.toHaveBeenCalled();
    });

    it("does not mention a Blog nobody touched", async () => {
      await openChangeTime(own());
      await waitFor(() => expect(rowNames()).toHaveLength(3));
      type("X Post", local(8));
      onServer = live();
      press("Save times");
      await waitFor(() => expect(toasts()).toEqual(["Times saved."]));
      expect(api.publishHeadless).not.toHaveBeenCalled();
    });

    it("says that nothing was saved when only the Blog was changed", async () => {
      await openChangeTime(own());
      await waitFor(() => expect(rowNames()).toHaveLength(3));
      type("Blog", local(9));
      onServer = live();
      press("Save times");
      await waitFor(() => expect(toasts()).toEqual(["The Blog is live already. Nothing of yours is saved."]));
      expect(api.scheduleRuns).not.toHaveBeenCalled();
    });

    it("is told the same when the server refuses the time because it is live", async () => {
      api.publishHeadless.mockRejectedValueOnce(
        new APIError("The Blog of this Campaign is already published.", "ALREADY_PUBLISHED", 409),
      );
      await openChangeTime(own());
      await waitFor(() => expect(rowNames()).toHaveLength(3));
      type("X Post", local(8));
      type("Blog", local(9));
      press("Save times");
      await waitFor(() => expect(toasts()).toEqual(["The post times are saved. The Blog is live already."]));
    });
  });

  describe("the post that carries the Blog is being sent", () => {
    const carried = () => blogged({ with_blog: true });
    const during = () =>
      scheduled([run(naive(6), "linkedin")], { with_blog: true, publish_job: openJob, publishing_platforms: ["x"] });
    const LOCKED = "Blog, may go live with the post being sent now";

    it("locks the Blog, and never promises that it stays hidden", async () => {
      const { rerender } = await openChangeTime(carried());
      await waitFor(() => expect(chip("Blog")).toHaveAttribute("aria-pressed", "true"));
      press("Blog");
      expect(screen.getByText(/It stays hidden\./)).toBeInTheDocument();
      rerender(page(during()));
      await waitFor(() => expect(chip(LOCKED)).toHaveAttribute("aria-disabled", "true"));
      expect(screen.queryByText(/stays hidden/)).toBeNull();
      fireEvent.click(chip(LOCKED));
      expect(screen.queryByText(/stays hidden/)).toBeNull();
      type("LinkedIn Post", local(9));
      press("Save time");
      await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalled());
      expect(api.scheduleRuns.mock.calls[0][2]).toEqual({ replace: true });
    });

    it("stops a save that finds out only then", async () => {
      await openChangeTime(carried());
      await waitFor(() => expect(chip("Blog")).toHaveAttribute("aria-pressed", "true"));
      press("Blog");
      press("X Post");
      type("LinkedIn Post", local(9));
      onServer = during();
      press("Save time");
      expect(await within(bar()).findByRole("alert")).toHaveTextContent(
        "The Blog may go live with the post being sent now. Nothing is saved yet. Press Save time to save the rest.",
      );
      expect(api.scheduleRuns).not.toHaveBeenCalled();
      expect(chip(LOCKED)).toBeInTheDocument();
    });
  });

  it("does not bring back a time removed elsewhere because the post had failed before", async () => {
    await openChangeTime(two({ failed_platforms: ["x"] }));
    await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post"]));
    type("LinkedIn Post", local(9));
    onServer = social([run(naive(6), "linkedin")], { failed_platforms: ["x"] });
    press("Save times");
    expect(await within(bar()).findByRole("alert")).toHaveTextContent(
      "The times were changed somewhere else. X Post has no time any more. Nothing of yours is saved yet.",
    );
    expect(api.scheduleRuns).not.toHaveBeenCalled();
    expect(rowNames()).toEqual(["LinkedIn Post"]);
  });

  it("is no change when a post that failed before goes out again and fails again", async () => {
    const { rerender } = await openChangeTime(two({ failed_platforms: ["x"] }));
    await waitFor(() => expect(rowNames()).toHaveLength(2));
    type("LinkedIn Post", local(9));
    rerender(
      page(social([run(naive(6), "linkedin")], { publish_job: openJob, publishing_platforms: ["x"], failed_platforms: ["x"] })),
    );
    await waitFor(() => expect(rowNames()).toEqual(["LinkedIn Post"]));
    rerender(page(social([run(naive(6), "linkedin")], { failed_platforms: ["x"] })));
    press("Save time");
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalledTimes(1));
    expect(within(bar()).queryByRole("alert")).toBeNull();
  });

  it("says the same when only the save finds out that all posts are sent and the Blog still waits", async () => {
    await openChangeTime(blogged({ ...article, article_scheduled_at: naive(7) }));
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("Blog", local(9));
    onServer = campaign({ ...article, status: "published", article_scheduled_at: naive(7), published_platforms: ["x", "linkedin"] });
    press("Save times");
    await waitFor(() =>
      expect(toasts()).toEqual([
        "The posts were sent while you were choosing times. What you typed is not saved. Press Change Blog time to try again.",
      ]),
    );
    expect(api.scheduleRuns).not.toHaveBeenCalled();
    expect(opener()).toHaveAttribute("aria-expanded", "false");
  });

  it("closes when only the Blog still waits: no other form opens, and it says what is not saved", async () => {
    const { rerender } = await openChangeTime(blogged({ ...article, article_scheduled_at: naive(7) }));
    await waitFor(() => expect(rowNames()).toHaveLength(3));
    type("Blog", local(9));
    rerender(
      page(
        campaign({
          ...article,
          status: "published",
          article_scheduled_at: naive(7),
          published_platforms: ["x", "linkedin"],
          publish_job: { id: "j", status: "complete", error_details: null, attempt_count: 1 } as Campaign["publish_job"],
        }),
      ),
    );
    await waitFor(() => expect(opener()).toHaveTextContent("Change Blog time"));
    expect(opener()).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("This moves the Blog to the time you choose.")).toBeNull();
    expect(toasts()).toEqual([
      "The posts were sent while you were choosing times. What you typed is not saved. Press Change Blog time to try again.",
    ]);
  });

  describe("one time for all, and somebody split the times", () => {
    const together = () => social([run(naive(5), "x", "linkedin")]);
    const split = () => two({ schedule_runs: [run(naive(5), "x"), run(naive(7), "linkedin")] });
    const said = `The times were changed somewhere else. LinkedIn Post is now set for ${words(7)}.`;

    it("shows a row for each when the page finds out, and asks for nothing", async () => {
      const { rerender } = await openChangeTime(together());
      await waitFor(() => expect(differentTimes()).toHaveAttribute("aria-checked", "false"));
      rerender(page(split()));
      await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post"]));
      expect(field("X Post")).toHaveValue(local(5));
      expect(field("LinkedIn Post")).toHaveValue(local(7));
      expect(bodyOf(within(bar()).getByRole("alert"))).toBe(said);
    });

    it("shows a row for each when the save finds out", async () => {
      await openChangeTime(together());
      await waitFor(() => expect(differentTimes()).toHaveAttribute("aria-checked", "false"));
      onServer = split();
      press("Save time");
      await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post"]));
      expect(bodyOf(within(bar()).getByRole("alert"))).toBe(said);
      expect(chip("Save times")).not.toHaveAttribute("aria-disabled", "true");
    });

    it("keeps the one time that was typed", async () => {
      await openChangeTime(together());
      await waitFor(() => expect(differentTimes()).toHaveAttribute("aria-checked", "false"));
      press("Custom");
      type("Schedule date and time", local(9));
      onServer = split();
      press("Save time");
      expect(await within(bar()).findByRole("alert")).toHaveTextContent(
        `${said} Nothing of yours is saved yet. Press Save time to use the time above.`,
      );
      expect(field("Schedule date and time")).toHaveValue(local(9));
    });
  });

  describe("all connected platforms, one of them removed from the Campaign", () => {
    const all = () => social([run(naive(5))], { excluded_platforms: ["instagram"] });
    beforeEach(() =>
      api.getPostFormats.mockResolvedValue({
        posts: [leg("x"), leg("linkedin"), leg("instagram", { post_format: "reel", included: false })],
      }),
    );

    it("has nothing to save when nothing changed", async () => {
      await openChangeTime(all());
      press("Save time");
      await waitFor(() => expect(toasts()).toEqual(["Nothing to save."]));
      expect(api.scheduleRuns).not.toHaveBeenCalled();
    });

    it("stays all connected platforms when only the time moves", async () => {
      await openChangeTime(all());
      press("Custom");
      type("Schedule date and time", local(9));
      press("Save time");
      await waitFor(() => expect(api.reschedule).toHaveBeenCalledWith("c1", iso(9)));
      expect(api.scheduleRuns).not.toHaveBeenCalled();
    });
  });
});

describe("what the bar says on a phone", () => {
  // jsdom does not scroll.
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
  });
  const short = () => bar().querySelector<HTMLElement>("[data-next-time]")!;
  const allTimes = () => within(bar()).getByRole("button", { name: "All times" });

  it("closes All times when it leads to the post that failed", async () => {
    api.getPostFormats.mockResolvedValue({
      posts: [leg("x"), leg("linkedin", { status: "failed", publish_error: "LinkedIn said no." })],
    });
    render(page(social([run(naive(5), "x"), run(naive(6), "instagram")], { failed_platforms: ["linkedin"] })));
    await waitFor(() => expect(short()).toBeTruthy());
    act(() => (editors.props.onEditableSectionsChange as (p: string[]) => void)(["linkedin"]));
    fireEvent.click(allTimes());
    expect(allTimes()).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(within(short()).getByRole("button", { name: "See what happened to the LinkedIn post" }));
    expect(allTimes()).toHaveAttribute("aria-expanded", "false");
  });

  it("gives a post that may be live its own line above All times, and leaves it out of the count", async () => {
    render(
      page(
        social([run(naive(5), "linkedin"), run(naive(6), "instagram")], {
          unknown_result_platforms: ["x"],
          published_platforms: ["threads"],
        }),
      ),
    );
    await waitFor(() => expect(bodyOf(short())).toMatch(/X Post: May already be live\./));
    expect(bodyOf(short())).toMatch(/^1 published\./);
    expect(bodyOf(short())).not.toMatch(/\d may be live/);
    fireEvent.click(allTimes());
    fireEvent.click(within(short()).getByRole("button", { name: "Check it, the X post" }));
    expect(allTimes()).toHaveAttribute("aria-expanded", "false");
  });

  it("leads from a blog site that may be live to its two answers in the list", async () => {
    render(
      page(
        social([run(naive(5), "linkedin"), run(naive(6), "instagram")], { unknown_result_platforms: ["wordpress"] }),
      ),
    );
    await waitFor(() => expect(bodyOf(short())).toMatch(/WordPress: May already be live\./));
    fireEvent.click(within(short()).getByRole("button", { name: "Check it, WordPress" }));
    expect(allTimes()).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("list", { name: "What goes out when" });
    expect(within(list).getByRole("button", { name: /^It is live/ })).toBeInTheDocument();
    await waitFor(() => expect(list.querySelector("[data-result-line=wordpress]")).toHaveFocus());
  });
});

it("tells the post cards which posts are being sent", async () => {
  render(page(social([run(naive(6), "x")], { publish_job: openJob, publishing_platforms: ["linkedin"] })));
  await waitFor(() => expect(editors.props.publishingPlatforms).toEqual(["linkedin"]));
});

describe("scheduling again what did not go out", () => {
  const done = { id: "j", status: "complete", error_details: '{"x":"success"}', attempt_count: 1 } as Campaign["publish_job"];
  const over = (more: Partial<Campaign>) =>
    campaign({ campaign_type: "social_only", blog_html: null, publish_job: done, published_platforms: ["x"], ...more });
  const FAILED = leg("linkedin", { status: "failed", publish_error: "LinkedIn said no." });
  const times = async (...names: string[]) => {
    press("Schedule");
    fireEvent.click(differentTimes());
    expect(rowNames()).toEqual(names);
    names.forEach((name, i) => type(name, local(5 + i)));
    press(/^Schedule \d platforms$/);
    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalledTimes(1));
    return api.scheduleRuns.mock.calls[0];
  };

  it("gives the rest of a Published Campaign times of their own, and does not offer what is out", async () => {
    render(page(over({ status: "published" })));
    press("Publish to more platforms");
    await waitFor(() => expect(chip("LinkedIn Post")).toHaveAttribute("aria-pressed", "true"));
    expect(chip("X Post, already published")).toHaveAttribute("aria-disabled", "true");
    expect(await times("LinkedIn Post", "Instagram Reel")).toEqual([
      "c1",
      [
        { scheduled_at: iso(5), platforms: ["linkedin"] },
        { scheduled_at: iso(6), platforms: ["instagram"] },
      ],
      { withBlog: true },
    ]);
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("offers a failed post of a Partly published Campaign a new time, and no Publish now, which the server refuses", async () => {
    api.getPostFormats.mockResolvedValue({ posts: [leg("x", { status: "published" }), FAILED, leg("instagram")] });
    render(page(over({ status: "partially_published", failed_platforms: ["linkedin"] })));
    press("Publish to more platforms");
    await waitFor(() => expect(chip("LinkedIn Post")).toHaveAttribute("aria-pressed", "true"));
    expect(within(bar()).queryByRole("button", { name: "Publish now" })).toBeNull();
    const [, runs] = await times("LinkedIn Post", "Instagram Post");
    expect(runs.map((r: ScheduleRun) => r.platforms)).toEqual([["linkedin"], ["instagram"]]);
  });

  it("does the same for a Failed Campaign, and never for a post that may be live", async () => {
    api.getPostFormats.mockResolvedValue({ posts: [leg("x"), FAILED, leg("instagram", { status: "failed" })] });
    render(
      page(
        over({
          status: "failed",
          published_platforms: [],
          failed_platforms: ["linkedin", "instagram"],
          unknown_result_platforms: ["x"],
          publish_job: { ...done!, status: "failed", error_details: '{"linkedin":"no","instagram":"no"}' },
        }),
      ),
    );
    press("Choose a new time");
    await waitFor(() => expect(chip("LinkedIn Post")).toHaveAttribute("aria-pressed", "true"));
    expect(within(bar()).queryByRole("button", { name: /^X Post/ })).toBeNull();
    expect(within(bar()).queryByRole("button", { name: "Publish now" })).toBeNull();
    await times("LinkedIn Post", "Instagram Post");
  });

  it("gives a Blog alone its time on its article, and without an article asks for a post next to it", async () => {
    const partly = over({
      campaign_type: "blog_full",
      blog_html: "<p>Text</p>",
      status: "partially_published",
      published_platforms: ["x", "linkedin", "instagram"],
    });
    const only = async (c: Campaign) => {
      render(page(c));
      press("Publish to more platforms");
      await waitFor(() => expect(chip("Blog")).toHaveAttribute("aria-pressed", "true"));
      press("Schedule");
      press("Custom");
      type("Schedule date and time", local(5));
    };
    await only({ ...partly, article_id: "a1", article_slug: "pruning", article_status: "hidden" });
    press("Schedule the article");
    await waitFor(() => expect(api.articleSchedule).toHaveBeenCalledWith("a1", iso(5)));
    expect(api.publishHeadless).not.toHaveBeenCalled();
    cleanup();

    await only(partly);
    expect(chip("Schedule the article")).toHaveAccessibleDescription("Tick a post too. Here the Blog can only go out with one");
  });

  it("follows at once when the server has not told the page yet", async () => {
    const view = render(page(over({ status: "published" })));
    press("Publish to more platforms");
    await waitFor(() => expect(chip("LinkedIn Post")).toHaveAttribute("aria-pressed", "true"));
    await times("LinkedIn Post", "Instagram Reel");
    await waitFor(() => expect(within(bar()).queryByRole("button", { name: "Hide publish options" })).toBeNull());
    view.rerender(
      page(
        scheduled([run(naive(5), "linkedin"), run(naive(6), "instagram")], {
          campaign_type: "social_only",
          blog_html: null,
          published_platforms: ["x"],
        }),
      ),
    );
    await waitFor(() => expect(lines()).toHaveLength(3));
    expect(lines()[1]).toBe(`LinkedIn Post: Scheduled for ${words(5)}.`);
  });
});

describe("a time that passed", () => {
  const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString().replace("Z", "");
  const late = { article_id: "a1", article_slug: "pruning", article_status: "hidden" as const };

  it("is named when the approval came too late for a post", async () => {
    api.approve.mockResolvedValue({ id: "c1", status: "approved", client_id: "client-1", dropped_platforms: ["linkedin"] });
    render(page(social([run(ago(60), "linkedin"), run(naive(6), "x")], { status: "pending_approval" })));
    await waitFor(() => expect(chip("Approve")).not.toHaveAttribute("aria-disabled", "true"));
    press("Approve");
    await waitFor(() =>
      expect(addToast).toHaveBeenCalledWith(
        "Approved. LinkedIn Post did not go out: its time had passed. Post it now, or choose a new time.",
        "info",
        { duration: null, about: ["c1:linkedin"], action: expect.objectContaining({ label: "Go to post" }) },
      ),
    );
    // Its card gets the reason and the Retry: the posts are read once more after the approval.
    await waitFor(() =>
      expect(Math.max(...api.getPostFormats.mock.invocationCallOrder)).toBeGreaterThan(api.approve.mock.invocationCallOrder[0]),
    );
  });

  it("is named for several posts too, and nothing is said when none was late", async () => {
    api.approve.mockResolvedValueOnce({ id: "c1", status: "approved", client_id: "client-1", dropped_platforms: ["linkedin", "x"] });
    render(page(social([run(ago(60), "linkedin", "x")], { status: "pending_approval" })));
    press("Approve");
    await waitFor(() => expect(api.approve).toHaveBeenCalled());
    await waitFor(() =>
      expect(addToast).toHaveBeenCalledWith(
        "Approved. LinkedIn Post and X Post did not go out: their time had passed. Post them now, or choose new times.",
        "info",
        { duration: null, about: ["c1:linkedin", "c1:x"] },
      ),
    );
    cleanup();
    addToast.mockClear();
    api.approve.mockResolvedValueOnce({ id: "c1", status: "approved", client_id: "client-1" });
    render(page(social([run(naive(6), "x")], { status: "pending_approval" })));
    press("Approve");
    await waitFor(() => expect(api.approve).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(addToast).not.toHaveBeenCalled();
  });

  it("changes what an open review page says, by itself", () => {
    vi.useFakeTimers();
    try {
      const soon = new Date(Date.now() + 95_000).toISOString().replace("Z", "");
      render(page(social([run(soon, "x"), run(naive(6), "linkedin")], { status: "pending_approval" })));
      expect(screen.getByText(/Everything keeps its time, the first/)).toBeInTheDocument();
      act(() => void vi.advanceTimersByTime(94_000));
      expect(screen.getByText(/Everything keeps its time, the first/)).toBeInTheDocument();
      act(() => void vi.advanceTimersByTime(2_000));
      expect(screen.queryByText(/Everything keeps its time/)).toBeNull();
      expect(screen.getByText(/Its first time, .+, has passed\./)).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("leaves one statement about the Blog that lost its time: it does not go along", async () => {
    render(
      page(scheduled([run(naive(6), "linkedin")], { ...late, with_blog: true, article_unscheduled_reason: "time_passed" })),
    );
    expect(screen.getByText(/^The Blog did not go out: its time passed before you approved\./)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/^No time yet:/)).toHaveTextContent("No time yet: X Post, Instagram Reel, Blog."));
    expect(document.body).not.toHaveTextContent(/goes live with/);
  });

  describe("of the Blog, which the server puts live within the minute", () => {
    const due = (over: Partial<Campaign> = {}) =>
      scheduled([run(naive(5), "x"), run(naive(6), "linkedin")], { ...late, article_scheduled_at: ago(20), ...over });

    it("asks for no time, and saves the posts without a word about the Blog", async () => {
      await openChangeTime(due());
      await waitFor(() => expect(rowNames()).toEqual(["X Post", "LinkedIn Post", "Blog"]));
      expect(field("Blog")).toHaveValue("");
      expect(field("Blog")).toHaveAccessibleDescription("Goes live any moment");
      type("X Post", local(8));
      expect(chip("Save times")).not.toHaveAttribute("aria-disabled", "true");
      press("Save times");
      await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalledTimes(1));
      await waitFor(() => expect(addToast).toHaveBeenCalledWith("Times saved.", "success"));
      expect(api.publishHeadless).not.toHaveBeenCalled();
      expect(api.articleUnschedule).not.toHaveBeenCalled();
      expect(api.articleSchedule).not.toHaveBeenCalled();
    });

    it("still takes a new time that is typed for it", async () => {
      await openChangeTime(due());
      await waitFor(() => expect(rowNames()).toHaveLength(3));
      type("Blog", local(9));
      press("Save times");
      await waitFor(() => expect(api.publishHeadless).toHaveBeenCalledWith("c1", iso(9)));
      expect(api.scheduleRuns).not.toHaveBeenCalled();
    });

    it("does not unschedule the posts next to it: that would take its time away too", async () => {
      await openChangeTime(due());
      await waitFor(() => expect(rowNames()).toHaveLength(3));
      press("X Post");
      press("LinkedIn Post");
      expect(chip("Save time")).toHaveAttribute("aria-disabled", "true");
      expect(chip("Save time")).toHaveAccessibleDescription("The Blog goes live any moment. Wait until it is out");
    });

    it("empties its row by itself while the panel is open", async () => {
      const soon = new Date(Date.now() + 1500).toISOString().replace("Z", "");
      await openChangeTime(due({ article_scheduled_at: soon }));
      await waitFor(() => expect(rowNames()).toHaveLength(3));
      expect(field("Blog")).not.toHaveValue("");
      await waitFor(() => expect(field("Blog")).toHaveAccessibleDescription("Goes live any moment"), { timeout: 4000 });
      expect(chip("Save times")).not.toHaveAttribute("aria-disabled", "true");
    });
  });
});

describe("the last post is being sent", () => {
  it("says what is going on, and offers nothing to schedule or publish", async () => {
    render(
      page(
        campaign({
          campaign_type: "social_only",
          blog_html: null,
          publish_job: openJob,
          publishing_platforms: ["linkedin"],
          published_platforms: ["x"],
        }),
      ),
    );
    await waitFor(() => expect(lines()).toEqual(["X Post: Published.", "LinkedIn Post: Publishing now."]));
    await waitFor(() => expect(api.getPostFormats).toHaveBeenCalled());
    expect(within(bar()).queryByRole("button", { name: /^(Schedule|Publish now)/ })).toBeNull();
    expect(bar()).not.toHaveTextContent("Choose at least one post");
  });

  it("says that something is being sent when nobody names it", async () => {
    render(page(campaign({ campaign_type: "social_only", blog_html: null, publish_job: openJob })));
    await waitFor(() => expect(bar()).toHaveTextContent("Publishing now."));
    expect(within(bar()).queryByRole("button", { name: /^(Schedule|Publish now)/ })).toBeNull();
  });
});

describe("what the Unschedule dialog says is true now", () => {
  const before = (over: Partial<Campaign> = {}) =>
    scheduled([run(naive(5), "linkedin"), run(naive(6), "instagram")], {
      campaign_type: "social_only",
      blog_html: null,
      published_platforms: ["x"],
      ...over,
    });
  const linkedInOut = () =>
    scheduled([run(naive(6), "instagram")], {
      campaign_type: "social_only",
      blog_html: null,
      published_platforms: ["linkedin", "x"],
    });
  const allOut = () =>
    campaign({ status: "published", campaign_type: "social_only", blog_html: null, published_platforms: ["instagram", "linkedin", "x"] });
  const question = () => screen.findByRole("dialog", { name: "Unschedule the rest?" });

  it("counts a post that went out since the page was loaded", async () => {
    render(page(before()));
    await waitFor(() => expect(lines()[2]).toMatch(/^Instagram Reel/));
    onServer = linkedInOut();
    fireEvent.click(headerButton("Unschedule"));
    expect(await question()).toHaveTextContent(
      "The LinkedIn and X posts stay published. Instagram Reel loses its time and will not go out.",
    );
    // The page behind it follows.
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("changes while it is open", async () => {
    render(page(before()));
    await waitFor(() => expect(lines()[2]).toMatch(/^Instagram Reel/));
    fireEvent.click(headerButton("Unschedule"));
    expect(await question()).toHaveTextContent("LinkedIn Post and Instagram Reel lose their times");
    onServer = linkedInOut();
    await waitFor(
      () => expect(screen.getByRole("dialog")).toHaveTextContent("The LinkedIn and X posts stay published. Instagram Reel loses"),
      { timeout: 4000 },
    );
    // Also read out: the words change under the hands.
    expect(screen.getByText(/^The LinkedIn and X posts stay published\./)).toHaveAttribute("aria-live", "polite");
  });

  it("asks also when the first post went out only just now", async () => {
    render(page(before({ published_platforms: [] })));
    onServer = before();
    fireEvent.click(headerButton("Unschedule"));
    expect(await question()).toHaveTextContent("The X post stays published.");
    expect(api.cancelSchedule).not.toHaveBeenCalled();
  });

  it("has nothing to ask once everything is out, and says so", async () => {
    render(page(before()));
    onServer = allOut();
    fireEvent.click(headerButton("Unschedule"));
    await waitFor(() =>
      expect(addToast).toHaveBeenCalledWith("Too late to unschedule. This Campaign is already published.", "info"),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.cancelSchedule).not.toHaveBeenCalled();
  });

  it("closes, and says so, when the last post goes out while it is open", async () => {
    render(page(before()));
    fireEvent.click(headerButton("Unschedule"));
    await question();
    onServer = allOut();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 4000 });
    expect(addToast).toHaveBeenCalledTimes(1);
    expect(addToast).toHaveBeenCalledWith("Too late to unschedule. This Campaign is already published.", "info");
    expect(api.cancelSchedule).not.toHaveBeenCalled();
  });

  it("still asks with what the page knows when the Campaign cannot be read", async () => {
    render(page(before()));
    api.get.mockRejectedValue(new Error("offline"));
    fireEvent.click(headerButton("Unschedule"));
    expect(await question()).toHaveTextContent("The X post stays published.");
  });
});

describe("the message about a post that was late for its approval", () => {
  const ago = new Date(Date.now() - 60_000).toISOString().replace("Z", "");
  const approved = (over: Partial<Campaign> = {}) =>
    social([run(naive(6), "x")], { failed_platforms: ["linkedin"], ...over });
  async function approveLate() {
    api.approve.mockResolvedValue({ id: "c1", status: "approved", client_id: "client-1", dropped_platforms: ["linkedin"] });
    const view = render(page(social([run(ago, "linkedin"), run(naive(6), "x")], { status: "pending_approval" })));
    await waitFor(() => expect(chip("Approve")).not.toHaveAttribute("aria-disabled", "true"));
    press("Approve");
    await waitFor(() => expect(addToast).toHaveBeenCalledTimes(1));
    view.rerender(page(approved()));
    const about = addToast.mock.calls[0][2].about;
    expect(about).toEqual(["c1:linkedin"]);
    // Nothing is settled yet: its old time, long past, is no new one.
    expect(settleToasts.mock.calls.flat(2)).not.toContain("c1:linkedin");
    return view;
  }

  it.each([
    ["it has a new time", approved({ schedule_runs: [run(naive(5), "linkedin"), run(naive(6), "x")] })],
    ["it is being sent", approved({ publishing_platforms: ["linkedin"] })],
    ["it is out", approved({ failed_platforms: [], published_platforms: ["linkedin"] })],
  ])("goes away when %s", async (_, next) => {
    const view = await approveLate();
    view.rerender(page(next));
    await waitFor(() => expect(settleToasts.mock.calls.flat(2)).toContain("c1:linkedin"));
  });
});

describe("the first time field is in view", () => {
  /** A phone: the bar stands from 72 to 760, its pinned buttons from 667, and the panel below the edge. */
  const FIELD = { top: 655, bottom: 751 };
  let rects: ReturnType<typeof vi.spyOn>;
  const scrollTo = vi.fn();
  const layout = (field: { top: number; bottom: number }, panelTop: number, panelEnd: number) => {
    const at = (top: number, bottom: number) => ({ top, bottom }) as DOMRect;
    rects = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.dataset.publishBar === "") return at(72, 760);
      if (this.dataset.barPinned !== undefined) return at(667, 760);
      if (this.nextElementSibling instanceof HTMLElement && this.nextElementSibling.dataset.barPinned !== undefined) {
        return at(panelEnd - 20, panelEnd);
      }
      if (this.querySelector(":scope > [data-bar-pinned]")) return at(panelTop, panelEnd + 93);
      return at(field.top, field.bottom);
    });
  };
  const reduced = (on: boolean) =>
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: on && query.includes("reduce"), addEventListener() {}, removeEventListener() {},
    }));

  beforeEach(() => {
    scrollTo.mockClear();
    Object.assign(HTMLElement.prototype, { scrollTo });
    reduced(false);
  });
  afterEach(() => {
    rects.mockRestore();
    vi.unstubAllGlobals();
    delete (HTMLElement.prototype as { scrollTo?: unknown }).scrollTo;
  });

  const SOME: Partial<Campaign> = { campaign_type: "social_only", blog_html: null, published_platforms: ["x"] };
  const failed = { id: "j", status: "failed", error_details: '{"linkedin":"no"}', attempt_count: 1 } as Campaign["publish_job"];
  it.each([
    ["Approved", campaign(), "Schedule", null],
    ["Published", campaign({ ...SOME, status: "published" }), "Schedule", "Publish to more platforms"],
    ["Partly published", campaign({ ...SOME, status: "partially_published" }), "Schedule", "Publish to more platforms"],
    ["Failed", campaign({ ...SOME, published_platforms: [], status: "failed", publish_job: failed }), "Schedule", "Choose a new time"],
    ["Scheduled", scheduled([run(naive(5), "x", "linkedin")]), "Change time", null],
  ])("when the times open, and when Different times goes on or off: %s", async (_, c, opens, first) => {
    render(page(c));
    if (first) press(first);
    layout(FIELD, 587, 780);
    if (opens === "Schedule") {
      await waitFor(() => expect(chip("LinkedIn Post")).toHaveAttribute("aria-pressed", "true"));
      press("Schedule");
    } else {
      fireEvent.click(headerButton("Change time"));
      await within(bar()).findByRole("button", { name: "LinkedIn Post" });
    }
    // The whole panel fits: its end stands above the pinned buttons.
    expect(scrollTo).toHaveBeenCalledTimes(1);
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 780 - 667, behavior: "smooth" });
    expect(scrollTo.mock.contexts[0]).toBe(bar());
    await waitFor(() => expect(within(bar()).getByRole("switch")).toBeInTheDocument());
    fireEvent.click(differentTimes());
    expect(scrollTo).toHaveBeenCalledTimes(2);
    fireEvent.click(differentTimes());
    expect(scrollTo).toHaveBeenCalledTimes(3);
  });

  it("never scrolls the switch away for more rows than fit", async () => {
    layout(FIELD, 587, 1500);
    await openSchedule();
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 587 - 72, behavior: "smooth" });
  });

  it("jumps there without movement for a person who asked for less of it", async () => {
    reduced(true);
    layout(FIELD, 587, 780);
    await openSchedule();
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 113, behavior: "auto" });
  });

  it("leaves a bar alone that shows it already, as on a desktop", async () => {
    layout({ top: 552, bottom: 635 }, 500, 640);
    await openSchedule();
    fireEvent.click(differentTimes());
    press("LinkedIn Post");
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it("does not scroll twice when the panel takes the keyboard focus", async () => {
    layout(FIELD, 587, 780);
    render(page(campaign()));
    await waitFor(() => expect(chip("X Post")).toHaveAttribute("aria-pressed", "true"));
    chip("Schedule").focus();
    press("Schedule");
    expect(document.activeElement).toHaveAttribute("role", "group");
    expect(bar().scrollTop).toBe(0);
    expect(scrollTo).toHaveBeenCalledTimes(1);
  });

  it("shows the field that Custom opens", async () => {
    layout({ top: 552, bottom: 600 }, 500, 640);
    await openSchedule();
    rects.mockRestore();
    layout(FIELD, 500, 780);
    press("Custom");
    expect(scrollTo).toHaveBeenCalledTimes(1);
  });
});
