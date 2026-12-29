import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ArticleEditor } from "@/app/(app)/blog/[id]/article-editor";
import { articlePollDelay } from "@/app/(app)/blog/[id]/publishing-card";
import { BlogEditor } from "@/components/campaigns/BlogEditor";
import { APIError, articlesApi, subscriptionsApi } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { Article } from "@/lib/types";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  articlesApi: {
    get: vi.fn(),
    listRevisions: vi.fn(),
    patch: vi.fn(),
    publish: vi.fn(),
    schedule: vi.fn(),
    unschedule: vi.fn(),
    delete: vi.fn(),
  },
  subscriptionsApi: { getMe: vi.fn() },
}));

vi.mock("@/components/campaigns/BlogEditor", () => ({
  BlogEditor: vi.fn(() => null),
  _DOMPURIFY_CONFIG: {},
}));

// Local clock parts, so the text is the same in every time zone.
const AT = new Date(2099, 0, 5, 9, 0).toISOString();
const AT_TEXT = /^Scheduled for Mon 5 Jan 2099, 9:00 AM .+\.$/;

function makeArticle(overrides: Partial<Article> = {}): Article {
  return {
    id: "a1",
    client_id: "client-1",
    campaign_id: null,
    slug: "field-notes",
    title: "Field notes",
    html: "<p>Some words</p>",
    excerpt: null,
    meta_description: null,
    featured_image_url: null,
    featured_image_alt: null,
    author: null,
    tags: null,
    category: null,
    status: "hidden",
    reading_time_minutes: 1,
    published_at: "2026-12-01T00:00:00",
    scheduled_at: null,
    first_published_at: null,
    origin: "app",
    created_at: "2026-12-01T00:00:00",
    updated_at: "2026-12-01T00:00:00",
    ...overrides,
  };
}

const scheduled = (overrides: Partial<Article> = {}) => makeArticle({ scheduled_at: AT, ...overrides });
const published = (overrides: Partial<Article> = {}) =>
  makeArticle({ status: "published", first_published_at: "2026-12-01T00:00:00", ...overrides });

/** The server's article: reads give this one, and every action changes it. */
let server: Article;

function renderEditor() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  render(
    <QueryClientProvider client={qc}>
      <ArticleEditor articleId="a1" />
    </QueryClientProvider>,
  );
  return { qc, invalidate };
}

async function card() {
  return within(await screen.findByRole("region", { name: "Publishing" }));
}

function pickTomorrow(region: ReturnType<typeof within>, opener = "Schedule", confirm = "Schedule article") {
  fireEvent.click(region.getByRole("button", { name: opener }));
  fireEvent.click(region.getByRole("button", { name: "Tomorrow 9 AM" }));
  fireEvent.click(region.getByRole("button", { name: confirm }));
}

beforeEach(() => {
  vi.clearAllMocks();
  server = makeArticle();
  const answer = (change: Partial<Article>) => async () => {
    server = { ...server, ...change };
    return server;
  };
  vi.mocked(articlesApi.get).mockImplementation(async () => server);
  vi.mocked(articlesApi.listRevisions).mockResolvedValue({ items: [] } as never);
  vi.mocked(articlesApi.patch).mockImplementation(async (_id, change) => answer(change as Partial<Article>)());
  vi.mocked(articlesApi.publish).mockImplementation(
    answer({ status: "published", scheduled_at: null, first_published_at: "2026-12-28T10:00:00" }),
  );
  vi.mocked(articlesApi.schedule).mockImplementation(async (_id, at) => answer({ scheduled_at: at })());
  vi.mocked(articlesApi.unschedule).mockImplementation(answer({ scheduled_at: null }));
  vi.mocked(articlesApi.delete).mockResolvedValue(undefined);
  vi.mocked(subscriptionsApi.getMe).mockResolvedValue({ status: "active" } as never);
  useUIStore.setState({ upgradePromptMessage: null, toasts: [] });
});

afterEach(() => {
  vi.useRealTimers();
  document.body.style.overflow = "";
});

describe("Publish now", () => {
  it("publishes, says so once, and shows the switch as visible", async () => {
    renderEditor();
    const region = await card();
    const state = region.getByRole("status");
    expect(state).toHaveTextContent("Hidden until you publish it.");
    expect(region.queryByRole("switch")).toBeNull();

    fireEvent.click(region.getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(state).toHaveTextContent(/^Published\.$/));
    // The same region changes: read once, with no toast repeating it.
    expect(state).toBeInTheDocument();
    expect(useUIStore.getState().toasts).toHaveLength(0);
    expect(region.getByRole("switch", { name: "Visible to readers" })).toHaveAttribute("aria-checked", "true");
    expect(region.getByRole("heading", { name: "Publishing" })).toHaveFocus();
    expect(region.queryByRole("button", { name: "Delete article" })).toBeNull();
  });

  it("gives the reason on the button when there is no text", async () => {
    server = makeArticle({ html: "<p></p>" });
    renderEditor();
    const region = await card();
    const publish = region.getByRole("button", { name: "Publish now" });
    expect(publish).toHaveAttribute("aria-disabled", "true");
    expect(publish).toHaveAccessibleDescription("Write something first.");
    const schedule = region.getByRole("button", { name: "Schedule" });
    expect(schedule).toHaveAttribute("aria-disabled", "true");
    expect(schedule).toHaveAccessibleDescription("Write something first.");
    fireEvent.click(schedule);
    expect(region.queryByRole("button", { name: "Tomorrow 9 AM" })).toBeNull();
    fireEvent.click(publish);
    expect(articlesApi.publish).not.toHaveBeenCalled();
  });

  it("follows the text being typed, before it is saved", async () => {
    server = makeArticle({ html: "" });
    renderEditor();
    const region = await card();
    const props = vi.mocked(BlogEditor).mock.calls.at(-1)![0] as { onContentChange: (empty: boolean) => void };
    act(() => props.onContentChange(false));
    expect(region.getByRole("button", { name: "Publish now" })).not.toHaveAttribute("aria-disabled");
    act(() => props.onContentChange(true));
    expect(region.getByRole("button", { name: "Publish now" })).toHaveAttribute("aria-disabled", "true");
  });

  it("saves what is typed first", async () => {
    renderEditor();
    const region = await card();
    fireEvent.change(screen.getByRole("textbox", { name: "Article title" }), { target: { value: "New title" } });
    fireEvent.click(region.getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(articlesApi.publish).toHaveBeenCalled());
    expect(articlesApi.patch).toHaveBeenCalledWith("a1", { title: "New title" });
    expect(vi.mocked(articlesApi.patch).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(articlesApi.publish).mock.invocationCallOrder[0],
    );
  });

  it("publishes nothing while a change is not saved", async () => {
    vi.mocked(articlesApi.patch).mockRejectedValue(new APIError("Offline", "NETWORK_ERROR", 0));
    renderEditor();
    const region = await card();
    fireEvent.change(screen.getByRole("textbox", { name: "Article title" }), { target: { value: "New title" } });
    fireEvent.click(region.getByRole("button", { name: "Publish now" }));
    expect(await region.findByRole("alert")).toHaveTextContent("Some changes are not saved.");
    expect(articlesApi.publish).not.toHaveBeenCalled();
  });

  it("shows the server's message when it fails", async () => {
    vi.mocked(articlesApi.publish).mockRejectedValue(new APIError("Write some text first.", "NO_CONTENT", 400));
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Publish now" }));
    expect(await region.findByRole("alert")).toHaveTextContent("Write some text first.");
    expect(region.getByRole("status")).toHaveTextContent("Hidden until you publish it.");
  });
});

describe("Schedule", () => {
  it("schedules, says when in the one live region, and refreshes the lists", async () => {
    // September: some browsers shorten it to "Sept".
    vi.useFakeTimers({ shouldAdvanceTime: true, now: new Date(2026, 8, 15, 12, 0) });
    const { invalidate } = renderEditor();
    const region = await card();
    const state = region.getByRole("status");
    pickTomorrow(region);
    await waitFor(() => expect(state).toHaveTextContent(/^Scheduled for Wed 16 Sep 2026, 9:00 AM .+\.$/));
    expect(articlesApi.schedule).toHaveBeenCalledWith("a1", new Date(2026, 8, 16, 9, 0).toISOString());
    expect(region.getByRole("button", { name: "Change time" })).toBeInTheDocument();
    expect(region.getByRole("button", { name: "Unschedule" })).toBeInTheDocument();
    expect(region.getByText("Edits save as you type. The latest text goes out.")).toBeInTheDocument();
    expect(region.queryByRole("button", { name: "Tomorrow 9 AM" })).toBeNull();
    expect(region.getByRole("heading", { name: "Publishing" })).toHaveFocus();
    expect(useUIStore.getState().toasts).toHaveLength(0);
    expect(screen.getAllByText("Scheduled")).toHaveLength(1);
    const keys = invalidate.mock.calls.map(([filters]) => (filters?.queryKey as string[])[0]);
    expect(keys).toEqual(expect.arrayContaining(["articles", "campaigns", "calendar-campaigns", "calendar-review"]));
  });

  it("refuses a past time in the picker", async () => {
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Schedule" }));
    fireEvent.click(region.getByRole("button", { name: "Custom" }));
    fireEvent.change(region.getByLabelText("Schedule date and time"), { target: { value: "2020-01-01T09:00" } });
    expect(region.getAllByText("Choose a time in the future")).toHaveLength(1);
    fireEvent.click(region.getByRole("button", { name: "Schedule article" }));
    expect(articlesApi.schedule).not.toHaveBeenCalled();
  });

  it("fills Change time from a naive server time, and sends the exact time chosen", async () => {
    const at = new Date(2099, 0, 5, 9, 0);
    server = scheduled({ scheduled_at: at.toISOString().replace(".000Z", "") });
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Change time" }));
    if (!region.queryByLabelText("Schedule date and time")) fireEvent.click(region.getByRole("button", { name: "Custom" }));
    const input = region.getByLabelText("Schedule date and time");
    expect(input).toHaveValue("2099-01-05T09:00");
    fireEvent.change(input, { target: { value: "2099-01-06T10:30" } });
    fireEvent.click(region.getByRole("button", { name: "Save time" }));
    await waitFor(() =>
      expect(articlesApi.schedule).toHaveBeenCalledWith("a1", new Date(2099, 0, 6, 10, 30).toISOString()),
    );
  });

  it("says the last saved text goes out when a scheduled article was emptied", async () => {
    server = scheduled();
    renderEditor();
    const region = await card();
    const props = vi.mocked(BlogEditor).mock.calls.at(-1)![0] as { onContentChange: (empty: boolean) => void };
    act(() => props.onContentChange(true));
    expect(region.getByText("The text is empty, so the last saved text goes out.")).toBeInTheDocument();
    expect(region.getByRole("button", { name: "Change time" })).toHaveAttribute("aria-disabled", "true");
    expect(region.getByRole("button", { name: "Publish now" })).toHaveAttribute("aria-disabled", "true");
    expect(region.getByRole("button", { name: "Unschedule" })).toBeEnabled();
  });

  it("changes the time and unschedules", async () => {
    server = scheduled();
    renderEditor();
    const region = await card();
    expect(region.getByRole("status")).toHaveTextContent(AT_TEXT);
    pickTomorrow(region, "Change time", "Save time");
    await waitFor(() => expect(region.getByRole("status")).not.toHaveTextContent("2099"));
    fireEvent.click(region.getByRole("button", { name: "Unschedule" }));
    await waitFor(() => expect(region.getByRole("status")).toHaveTextContent("Hidden until you publish it."));
    expect(region.getByRole("button", { name: "Schedule" })).toBeInTheDocument();
  });

  it("returns focus to the button when the picker is cancelled", async () => {
    renderEditor();
    const region = await card();
    const opener = region.getByRole("button", { name: "Schedule" });
    fireEvent.click(opener);
    expect(opener).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(region.getByRole("button", { name: "Cancel" }));
    expect(opener).toHaveFocus();
    expect(opener).toHaveAttribute("aria-expanded", "false");
  });

  it("shows what is true now when the article went out in the meantime", async () => {
    server = scheduled();
    vi.mocked(articlesApi.unschedule).mockImplementation(async () => {
      server = published();
      throw new APIError("This article is already published.", "ALREADY_PUBLISHED", 409);
    });
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Unschedule" }));
    await waitFor(() => expect(region.getByRole("status")).toHaveTextContent(/^Published\.$/));
    // The old refusal is about a state that is gone.
    await waitFor(() => expect(region.queryByRole("alert")).toBeNull());
  });
});

describe("While the page is open", () => {
  it("shows the article published soon after its time, and keeps the typed text", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    server = scheduled({ scheduled_at: new Date(Date.now() + 60_000).toISOString() });
    const { invalidate } = renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Change time" }));
    expect(region.getByRole("button", { name: "Tomorrow 9 AM" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Slug"), { target: { value: "typed" } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(66_000);
    });
    expect(region.getByRole("status")).toHaveTextContent("Going out now. This can take a minute.");
    server = published();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(16_000);
    });
    expect(region.getByRole("status")).toHaveTextContent(/^Published\.$/);
    expect(screen.getByLabelText("Slug")).toHaveValue("typed");
    // The picker for the old time closes, and the lists hear about it.
    expect(region.queryByRole("button", { name: "Tomorrow 9 AM" })).toBeNull();
    const keys = invalidate.mock.calls.map(([filters]) => (filters?.queryKey as string[])[0]);
    expect(keys).toEqual(expect.arrayContaining(["articles", "campaigns", "calendar-campaigns", "calendar-review"]));
  });

  it("keeps the editor when a later read fails", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    server = scheduled({ scheduled_at: new Date(Date.now() + 60_000).toISOString() });
    renderEditor();
    await card();
    vi.mocked(articlesApi.get).mockRejectedValue(new APIError("Offline", "NETWORK_ERROR", 0));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(66_000);
    });
    expect(vi.mocked(articlesApi.get).mock.calls.length).toBeGreaterThan(1);
    expect(screen.getByRole("textbox", { name: "Article title" })).toHaveValue("Field notes");
  });

  it("asks only while the article waits, more often once it is due", () => {
    const now = Date.parse("2027-01-05T09:00:00Z");
    const at = (scheduled_at: string | null, status: Article["status"] = "hidden") =>
      articlePollDelay({ status, scheduled_at }, now);
    expect(at(null)).toBe(false);
    expect(at("2027-01-05T09:01:00", "published")).toBe(false);
    expect(at("2027-01-05T09:01:00")).toBe(65_000);
    expect(at("2027-01-09T09:00:00")).toBe(300_000);
    expect(at("2027-01-05T08:59:00")).toBe(15_000);
    expect(at("2027-01-05T08:00:00")).toBe(60_000);
  });
});

describe("Held by its Campaign", () => {
  const held = (overrides: Partial<Article> = {}) =>
    makeArticle({ origin: "campaign", campaign_id: "c1", campaign_status: "pending_approval", ...overrides });

  it("offers no Publish now before the approval, but still Schedule, as the server does", async () => {
    server = held();
    renderEditor();
    const region = await card();
    expect(region.getByText("Its Campaign needs review. Approve it before you publish.")).toBeInTheDocument();
    expect(region.getByRole("link", { name: "Review the Campaign" })).toHaveAttribute("href", "/campaigns/c1");
    expect(region.queryByRole("button", { name: "Publish now" })).toBeNull();
    pickTomorrow(region);
    await waitFor(() => expect(articlesApi.schedule).toHaveBeenCalledTimes(1));
    expect(await region.findByText(/does not go out until you approve the Campaign/)).toBeInTheDocument();
  });

  it("offers it again for an article that was public before", async () => {
    server = held({ first_published_at: "2026-12-01T00:00:00" });
    renderEditor();
    const region = await card();
    expect(region.queryByText(/needs review/)).toBeNull();
    fireEvent.click(region.getByRole("switch"));
    await waitFor(() => expect(articlesApi.publish).toHaveBeenCalled());
  });

  it("says a scheduled article does not go out until the Campaign is approved", async () => {
    server = held({ scheduled_at: AT });
    renderEditor();
    const region = await card();
    expect(region.getByText(/does not go out until you approve the Campaign/)).toBeInTheDocument();
    expect(region.queryByRole("button", { name: "Delete article" })).toBeNull();
    expect(region.queryByRole("button", { name: "Publish now" })).toBeNull();
    expect(region.queryByText(/The latest text goes out/)).toBeNull();
  });

  it("does not say Going out now, nor promise anything, once its time has passed", async () => {
    server = held({ scheduled_at: new Date(Date.now() - 60_000).toISOString() });
    renderEditor();
    const region = await card();
    expect(region.getByRole("status")).toHaveTextContent(/^This was due .+\.$/);
    expect(region.getByText(/Approving it now does not publish this article/)).toBeInTheDocument();
    expect(region.queryByText(/Going out now|We keep trying/)).toBeNull();
  });

  it("offers neither for a rejected Campaign, with the reason", async () => {
    server = held({ campaign_status: "rejected", unscheduled_reason: "campaign_rejected" });
    renderEditor();
    const region = await card();
    expect(
      region.getByText("Its Campaign was rejected, so this article cannot be published or scheduled."),
    ).toBeInTheDocument();
    expect(region.getByRole("link", { name: "Open the Campaign" })).toBeInTheDocument();
    for (const name of ["Publish now", "Schedule"]) expect(region.queryByRole("button", { name })).toBeNull();
    expect(region.queryByText(/lost its time/)).toBeNull();
  });

  it("claims nothing while the state of its Campaign is not known, and asks again", async () => {
    server = held({ campaign_status: undefined, scheduled_at: AT });
    renderEditor();
    const region = await card();
    expect(region.getByText("We could not check whether its Campaign needs review.")).toBeInTheDocument();
    expect(region.queryByText(/The latest text goes out|does not go out/)).toBeNull();
    server = held({ campaign_status: "approved", scheduled_at: AT });
    fireEvent.click(region.getByRole("button", { name: "Try again" }));
    expect(await region.findByText("Edits save as you type. The latest text goes out.")).toBeInTheDocument();
    expect(region.queryByText(/could not check/)).toBeNull();
  });
});

describe("A lost time", () => {
  it.each([
    ["time_passed", /Its time passed before its Campaign was approved/],
    ["blog_removed", /the blog was removed from its Campaign/],
    ["empty", /It was empty when its time came/],
  ] as const)("says why for %s", async (unscheduled_reason, text) => {
    server = makeArticle({ unscheduled_reason });
    renderEditor();
    expect((await card()).getByText(text)).toBeInTheDocument();
  });

  it("says nothing when it was unscheduled by hand, or has a time again", async () => {
    server = makeArticle({ unscheduled_reason: "by_hand" });
    renderEditor();
    const region = await card();
    expect(region.queryByText(/time passed|lost its time|was empty/)).toBeNull();
  });
});

describe("One action at a time", () => {
  it("holds the picker, Delete and every other button while one runs", async () => {
    server = scheduled();
    let finish = () => {};
    vi.mocked(articlesApi.unschedule).mockImplementation(
      () => new Promise((resolve) => (finish = () => resolve((server = makeArticle())))),
    );
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Unschedule" }));
    await waitFor(() => expect(articlesApi.unschedule).toHaveBeenCalled());
    for (const name of ["Publish now", "Change time", "Delete article"]) {
      const button = region.getByRole("button", { name });
      expect(button).toBeDisabled();
      fireEvent.click(button);
    }
    expect(region.queryByRole("button", { name: "Tomorrow 9 AM" })).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(articlesApi.publish).not.toHaveBeenCalled();
    await act(async () => finish());
    await waitFor(() => expect(region.getByRole("button", { name: "Schedule" })).toBeEnabled());
  });

  it("does not move focus away from the text when the action ends", async () => {
    let finish = () => {};
    vi.mocked(articlesApi.publish).mockImplementation(
      () => new Promise((resolve) => (finish = () => resolve((server = published())))),
    );
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(articlesApi.publish).toHaveBeenCalled());
    const titleField = screen.getByRole("textbox", { name: "Article title" });
    titleField.focus();
    await act(async () => finish());
    await waitFor(() => expect(region.getByRole("status")).toHaveTextContent(/^Published\.$/));
    expect(titleField).toHaveFocus();
  });
});

describe("Late", () => {
  it("says so after ten minutes, with Publish now as the main button", async () => {
    server = scheduled({ scheduled_at: new Date(Date.now() - 11 * 60_000).toISOString() });
    renderEditor();
    const region = await card();
    expect(region.getByRole("status")).toHaveTextContent(
      /^This was due .+ and has not gone out yet\. We keep trying\. You can publish it now\.$/,
    );
    const publish = region.getByRole("button", { name: "Publish now" });
    expect(region.getAllByRole("button")[0]).toBe(publish);
    expect(publish).toHaveClass("bg-ink");
    expect(region.getByRole("button", { name: "Change time" })).not.toHaveClass("bg-ink");
    fireEvent.click(publish);
    await waitFor(() => expect(region.getByRole("status")).toHaveTextContent(/^Published\.$/));
  });
});

describe("Visibility", () => {
  it("hides a published article and shows it again with the switch", async () => {
    server = published();
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("switch"));
    await waitFor(() => expect(region.getByRole("status")).toHaveTextContent("Hidden. Readers do not see it."));
    expect(articlesApi.patch).toHaveBeenCalledWith("a1", { status: "hidden" });
    expect(region.getByRole("switch")).toHaveAttribute("aria-checked", "false");
    expect(region.getByRole("button", { name: "Schedule" })).toBeInTheDocument();
    expect(region.queryByRole("button", { name: "Delete article" })).toBeNull();
    fireEvent.click(region.getByRole("switch"));
    await waitFor(() => expect(articlesApi.publish).toHaveBeenCalled());
    await waitFor(() => expect(region.getByRole("switch")).toHaveAttribute("aria-checked", "true"));
  });
});

describe("Delete", () => {
  it("saves nothing that was still waiting, forgets the article and refreshes the lists", async () => {
    const { qc, invalidate } = renderEditor();
    const region = await card();
    fireEvent.change(screen.getByRole("textbox", { name: "Article title" }), { target: { value: "Half typed" } });
    fireEvent.click(region.getByRole("button", { name: "Delete article" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete article" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/articles"));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 900));
    });
    expect(articlesApi.patch).not.toHaveBeenCalled();
    expect(qc.getQueryData(["article", "a1"])).toBeUndefined();
    expect(articlesApi.get).toHaveBeenCalledTimes(1);
    expect(invalidate.mock.calls.map(([f]) => (f?.queryKey as string[])[0])).toEqual(
      expect.arrayContaining(["articles", "campaigns", "calendar-campaigns", "calendar-review"]),
    );
  });

  it("asks first, then goes back to Blog", async () => {
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Delete article" }));
    expect(articlesApi.delete).not.toHaveBeenCalled();
    const dialog = within(screen.getByRole("dialog", { name: "Delete this article?" }));
    expect(dialog.getByText("This cannot be undone.")).toBeInTheDocument();
    fireEvent.click(dialog.getByRole("button", { name: "Delete article" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/articles"));
    expect(articlesApi.delete).toHaveBeenCalledWith("a1");
  });

  it("keeps the question open with the reason when it fails", async () => {
    vi.mocked(articlesApi.delete).mockRejectedValue(
      new APIError("This article cannot be deleted.", "ARTICLE_NOT_DELETABLE", 409),
    );
    renderEditor();
    const region = await card();
    fireEvent.click(region.getByRole("button", { name: "Delete article" }));
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.click(dialog.getByRole("button", { name: "Delete article" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("This article cannot be deleted.");
    expect(push).not.toHaveBeenCalled();
    // It changed somewhere else: what is true now is read again.
    await waitFor(() => expect(articlesApi.get).toHaveBeenCalledTimes(2));
  });
});

describe("Plan ended", () => {
  it("opens the upgrade prompt for Publish now and Schedule", async () => {
    vi.mocked(subscriptionsApi.getMe).mockResolvedValue({ status: "trial_expired" } as never);
    const { qc } = renderEditor();
    const region = await card();
    await waitFor(() => expect(qc.getQueryData(["subscription"])).toBeTruthy());
    for (const name of ["Publish now", "Schedule"]) {
      useUIStore.setState({ upgradePromptMessage: null });
      fireEvent.click(region.getByRole("button", { name }));
      expect(useUIStore.getState().upgradePromptMessage).toMatch(/^Your trial has ended\./);
    }
    expect(articlesApi.publish).not.toHaveBeenCalled();
    expect(region.queryByRole("button", { name: "Tomorrow 9 AM" })).toBeNull();
  });

  it("opens it too when only the server knows", async () => {
    vi.mocked(articlesApi.schedule).mockRejectedValue(new APIError("Payment due.", "PAYMENT_DUE", 403));
    renderEditor();
    const region = await card();
    pickTomorrow(region);
    await waitFor(() => expect(useUIStore.getState().upgradePromptMessage).toBe("Payment due."));
    expect(region.queryByRole("alert")).toBeNull();
  });
});

describe("On a phone", () => {
  it("jumps from the header to the card under the article", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    renderEditor();
    const region = await card();
    fireEvent.click(screen.getByRole("button", { name: "Publishing options" }));
    expect(region.getByRole("heading", { name: "Publishing" })).toHaveFocus();
  });
});
