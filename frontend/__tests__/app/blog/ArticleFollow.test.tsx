import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Suspense, use } from "react";
import { createRoot } from "react-dom/client";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Editor } from "@tiptap/react";
import { ArticleEditor, followArticle, hasContent, relativeDate } from "@/app/(app)/blog/[id]/article-editor";
import { APIError, articlesApi, subscriptionsApi } from "@/lib/api";
import { AUTOSAVE_DELAY_MS } from "@/hooks/useAutosave";
import type { Article } from "@/lib/types";

// The real editor of the article text: what it shows and what is saved are the point here.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  articlesApi: { get: vi.fn(), listRevisions: vi.fn(), patch: vi.fn(), restoreRevision: vi.fn(), publish: vi.fn(), schedule: vi.fn() },
  subscriptionsApi: { getMe: vi.fn() },
}));

function makeArticle(overrides: Partial<Article> = {}): Article {
  return {
    id: "a1",
    client_id: "client-1",
    campaign_id: null,
    slug: "field-notes",
    title: "Field notes",
    html: "<p>First text</p>",
    excerpt: "Old excerpt",
    meta_description: null,
    featured_image_url: null,
    featured_image_alt: null,
    author: null,
    tags: null,
    category: null,
    status: "published",
    reading_time_minutes: 1,
    published_at: "2026-12-01T00:00:00",
    scheduled_at: null,
    first_published_at: "2026-12-01T00:00:00",
    origin: "app",
    created_at: "2026-12-01T00:00:00",
    updated_at: "2026-12-01T00:00:00",
    ...overrides,
  };
}

let server: Article;

async function open() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <ArticleEditor articleId="a1" />
    </QueryClientProvider>,
  );
  await screen.findByRole("textbox", { name: "Article title" });
  /** Somebody else changed the article, and this page reads it again. */
  const readAgain = (change: Partial<Article>) =>
    act(async () => {
      server = { ...server, ...change };
      await qc.refetchQueries({ queryKey: ["article", "a1"] });
      // The query tells the page in the next tick.
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
  return { qc, readAgain };
}

const body = () => screen.getByRole("textbox", { name: "Edit article content" }) as HTMLElement & { editor: Editor };
const write = (text: string) => act(async () => void body().editor.commands.insertContentAt(1, text));
const wait = () => act(async () => void (await new Promise((r) => setTimeout(r, AUTOSAVE_DELAY_MS + 100))));

beforeEach(() => {
  vi.clearAllMocks();
  server = makeArticle();
  vi.mocked(articlesApi.get).mockImplementation(async () => server);
  vi.mocked(articlesApi.listRevisions).mockResolvedValue({ items: [] } as never);
  vi.mocked(articlesApi.patch).mockImplementation(async (_id, change) => (server = { ...server, ...(change as Partial<Article>) }));
  vi.mocked(subscriptionsApi.getMe).mockResolvedValue({ status: "active" } as never);
});

describe("a newer version read while the page is open: fields", () => {
  it("takes a field over and never writes the old value back", async () => {
    const { readAgain } = await open();
    await readAgain({ excerpt: "New excerpt", updated_at: "2026-12-02T00:00:00" });
    expect(screen.getByLabelText("Excerpt")).toHaveValue("New excerpt");
    await wait();
    expect(articlesApi.patch).not.toHaveBeenCalled();
  });

  it("keeps what is typed here, and saves only that", async () => {
    const { readAgain } = await open();
    fireEvent.change(screen.getByRole("textbox", { name: "Article title" }), { target: { value: "My title" } });
    await readAgain({ excerpt: "New excerpt" });
    expect(screen.getByRole("textbox", { name: "Article title" })).toHaveValue("My title");
    expect(screen.getByLabelText("Excerpt")).toHaveValue("New excerpt");
    await wait();
    expect(vi.mocked(articlesApi.patch).mock.calls).toEqual([["a1", { title: "My title" }]]);
  });

  it("does not let a read that started before a save bring the old value back", async () => {
    const { qc } = await open();
    let finishRead = () => {};
    const before = server;
    vi.mocked(articlesApi.get).mockImplementationOnce(
      () => new Promise((resolve) => (finishRead = () => resolve(before))),
    );
    void qc.refetchQueries({ queryKey: ["article", "a1"] });
    fireEvent.change(screen.getByLabelText("Excerpt"), { target: { value: "Typed here" } });
    await wait();
    expect(articlesApi.patch).toHaveBeenCalledTimes(1);
    await act(async () => finishRead());
    await wait();
    expect(screen.getByLabelText("Excerpt")).toHaveValue("Typed here");
    expect(articlesApi.patch).toHaveBeenCalledTimes(1);
  });

  it("takes only the saved fields from the answer, and asks before anything else on it is lost", async () => {
    await open();
    // Their new excerpt comes with the answer to this save; it is not on screen yet.
    server = { ...server, excerpt: "Their excerpt" };
    fireEvent.change(screen.getByRole("textbox", { name: "Article title" }), { target: { value: "My title" } });
    await wait();
    await wait();
    expect(vi.mocked(articlesApi.patch).mock.calls).toEqual([["a1", { title: "My title" }]]);
    expect(server.excerpt).toBe("Their excerpt");
  });
});

describe("a newer version read while the page is open: the text", () => {
  it("shows the new text when nothing was typed, saves nothing, and Undo does not bring the old one back", async () => {
    const { readAgain } = await open();
    expect(body()).toHaveTextContent("First text");
    await readAgain({ html: "<p>Second text</p>" });
    await waitFor(() => expect(body()).toHaveTextContent("Second text"));
    expect(body().editor.can().undo()).toBe(false);
    await wait();
    expect(articlesApi.patch).not.toHaveBeenCalled();

    // The next edit builds on the new text.
    await write("My ");
    await wait();
    expect(vi.mocked(articlesApi.patch).mock.calls).toEqual([["a1", { html: "<p>My Second text</p>" }]]);
  });

  it("asks when both changed, and saves over nothing until then", async () => {
    const { readAgain } = await open();
    await write("My ");
    await readAgain({ html: "<p>Second text</p>" });
    expect(screen.getByText("This article was changed somewhere else.", { exact: false })).toBeInTheDocument();
    expect(body()).toHaveTextContent("My First text");
    await wait();
    expect(articlesApi.patch).not.toHaveBeenCalled();
    expect(server.html).toBe("<p>Second text</p>");

    fireEvent.click(screen.getByRole("button", { name: "Keep my text" }));
    await waitFor(() => expect(articlesApi.patch).toHaveBeenCalledWith("a1", { html: "<p>My First text</p>" }));
  });

  it("loads the other text on request, and saves nothing", async () => {
    const { readAgain } = await open();
    await write("My ");
    await readAgain({ html: "<p>Second text</p>" });
    fireEvent.click(screen.getByRole("button", { name: "Load the other text" }));
    await waitFor(() => expect(body()).toHaveTextContent("Second text"));
    expect(screen.queryByRole("button", { name: "Keep my text" })).toBeNull();
    await wait();
    expect(articlesApi.patch).not.toHaveBeenCalled();
  });
});

describe("a save on top of a text that was changed somewhere else", () => {
  const alert = () => screen.queryByText("This article was changed somewhere else.", { exact: false });
  const patches = () => vi.mocked(articlesApi.patch).mock.calls.map(([, change]) => change);
  const typeTitle = (value: string) =>
    fireEvent.change(screen.getByRole("textbox", { name: "Article title" }), { target: { value } });
  let saves = 0;

  /** The server's rule: the version stands for the text, and a save based on another one is refused. */
  const store = (change: Partial<Article>) => {
    const text = JSON.stringify(change) !== JSON.stringify({});
    server = { ...server, ...change, ...(text ? { text_version: `v${(saves += 1)}` } : {}) };
    return server;
  };

  beforeEach(() => {
    saves = 0;
    server = makeArticle({ text_version: "v0" });
    vi.mocked(articlesApi.patch).mockImplementation(async (_id, { base_text_version: based, ...change }) => {
      if (based !== undefined && based !== server.text_version) {
        throw new APIError("This article was changed somewhere else.", "ARTICLE_CHANGED_ELSEWHERE", 409);
      }
      return store(change as Partial<Article>);
    });
  });

  it("sends the version its text is based on, and the new one with the next save", async () => {
    await open();
    await write("My ");
    await wait();
    typeTitle("My title");
    await wait();
    expect(patches()).toEqual([
      { html: "<p>My First text</p>", base_text_version: "v0" },
      { title: "My title", base_text_version: "v1" },
    ]);
    expect(alert()).toBeNull();
  });

  it("asks when the same text was changed in both places, writes nothing, and keeps mine on top of theirs", async () => {
    await open();
    store({ html: "<p>Second text</p>" });
    await write("My ");
    await wait();
    expect(alert()).toBeInTheDocument();
    expect(server.html).toBe("<p>Second text</p>");
    expect(body()).toHaveTextContent("My First text");
    expect(screen.queryByText(/was not saved/)).toBeNull();
    expect(patches()).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Keep my text" }));
    await wait();
    expect(patches()[1]).toEqual({ html: "<p>My First text</p>", base_text_version: "v1" });
    expect(server.html).toBe("<p>My First text</p>");
    expect(alert()).toBeNull();
  });

  it("loads the other text on request, and the next save builds on it", async () => {
    await open();
    store({ html: "<p>Second text</p>" });
    await write("My ");
    await wait();
    fireEvent.click(screen.getByRole("button", { name: "Load the other text" }));
    await waitFor(() => expect(body()).toHaveTextContent("Second text"));
    await wait();
    expect(patches()).toHaveLength(1);
    await write("Our ");
    await wait();
    expect(patches()[1]).toEqual({ html: "<p>Our Second text</p>", base_text_version: "v1" });
  });

  it("asks about a title too, by its name", async () => {
    await open();
    store({ title: "Their title" });
    typeTitle("My title");
    await wait();
    expect(screen.getByText(/^Changed in both places: the title\. Your text is not saved yet/)).toBeInTheDocument();
    expect(server.title).toBe("Their title");
    fireEvent.click(screen.getByRole("button", { name: "Load the other text" }));
    expect(screen.getByRole("textbox", { name: "Article title" })).toHaveValue("Their title");
    await wait();
    expect(patches()).toHaveLength(1);
  });

  it("saves a change that goes together with theirs without asking, and shows theirs", async () => {
    await open();
    store({ html: "<p>Second text</p>", excerpt: "Their excerpt" });
    typeTitle("My title");
    await wait();
    expect(patches()).toEqual([
      { title: "My title", base_text_version: "v0" },
      { title: "My title", base_text_version: "v1" },
    ]);
    expect(server).toMatchObject({ title: "My title", html: "<p>Second text</p>", excerpt: "Their excerpt" });
    expect(alert()).toBeNull();
    await waitFor(() => expect(body()).toHaveTextContent("Second text"));
    expect(screen.getByLabelText("Excerpt")).toHaveValue("Their excerpt");
    // The page follows from there: the next save is based on what is stored.
    await write("My ");
    await wait();
    expect(patches()[2]).toEqual({ html: "<p>My Second text</p>", base_text_version: "v2" });
  });

  it("never takes two saves right after each other for a conflict", async () => {
    await open();
    let finish = () => {};
    const stored = vi.mocked(articlesApi.patch).getMockImplementation()!;
    vi.mocked(articlesApi.patch).mockImplementationOnce(async (id, change) => {
      const answer = await stored(id, change);
      await new Promise<void>((resolve) => (finish = resolve));
      return answer;
    });
    typeTitle("My title");
    fireEvent.blur(screen.getByRole("textbox", { name: "Article title" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    // While that save runs, more is typed, and leaving the field saves at once.
    await write("My ");
    fireEvent.blur(body());
    await act(async () => finish());
    await waitFor(() => expect(server.html).toBe("<p>My First text</p>"));
    await wait();
    expect(vi.mocked(articlesApi.get)).toHaveBeenCalledTimes(1);
    expect(alert()).toBeNull();
    expect(server.title).toBe("My title");
  });

  it("does not take its own save, whose answer got lost, for somebody else's", async () => {
    await open();
    vi.mocked(articlesApi.patch).mockImplementationOnce(async (_id, change) => {
      store({ title: change.title });
      throw new APIError("Request failed", "NETWORK_ERROR", 0);
    });
    typeTitle("My title");
    await wait();
    typeTitle("My title");
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    await waitFor(() => expect(patches()).toHaveLength(3));
    expect(alert()).toBeNull();
    expect(server.title).toBe("My title");
  });

  it("saves as before when the server sends no version", async () => {
    server = makeArticle();
    vi.mocked(articlesApi.patch).mockImplementation(async (_id, change) => (server = { ...server, ...(change as Partial<Article>) }));
    await open();
    typeTitle("My title");
    await wait();
    expect(patches()).toEqual([{ title: "My title" }]);
  });

  it("reads the article again when the window gets the focus back, scheduled or not", async () => {
    await open();
    store({ html: "<p>Second text</p>" });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange", { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    await waitFor(() => expect(body()).toHaveTextContent("Second text"));
    expect(articlesApi.patch).not.toHaveBeenCalled();
  });

  it("keeps the version through publishing, whose answer is a newer object with the same text", async () => {
    server = makeArticle({ text_version: "v0", status: "hidden", first_published_at: null });
    vi.mocked(articlesApi.publish).mockImplementation(
      async () => (server = { ...server, status: "published", first_published_at: "2026-12-02T00:00:00", text_version: "v0b" }),
    );
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Publish now" }));
    await screen.findByRole("switch", { name: "Visible to readers" });
    await wait();
    await write("My ");
    await wait();
    expect(patches()).toEqual([{ html: "<p>My First text</p>", base_text_version: "v0b" }]);
  });
});

describe("publishing", () => {
  it("shows the text that went out when it is another one than here", async () => {
    server = makeArticle({ text_version: "v0", status: "hidden", first_published_at: null });
    vi.mocked(articlesApi.publish).mockImplementation(
      async () =>
        (server = { ...server, status: "published", first_published_at: "2026-12-02T00:00:00", html: "<p>Theirs</p>", text_version: "v1" }),
    );
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(body()).toHaveTextContent("Theirs"));
    await write("My ");
    await wait();
    expect(vi.mocked(articlesApi.patch).mock.calls).toEqual([
      ["a1", { html: "<p>My Theirs</p>", base_text_version: "v1" }],
    ]);
  });
});

describe("the first article after a page load", () => {
  const actEnvironment = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
  afterEach(() => {
    actEnvironment.IS_REACT_ACT_ENVIRONMENT = true;
  });

  it("shows the editor when the article is there at the first render", async () => {
    // "Write it myself" puts the new article in the cache, so the editor is made in the first render. Its
    // code is still loading then: React holds the finished page back while the loading state is new, and
    // TipTap ends an editor that is not mounted a tick after it was made.
    server = makeArticle({ html: "", status: "hidden", first_published_at: null });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["article", "a1"], server);
    const loaded = new Promise((resolve) => setTimeout(resolve, 20));
    const Page = () => {
      use(loaded);
      return <ArticleEditor articleId="a1" />;
    };
    const failed = vi.fn();
    const container = document.body.appendChild(document.createElement("div"));
    const root = createRoot(container, { onUncaughtError: failed });
    actEnvironment.IS_REACT_ACT_ENVIRONMENT = false;
    root.render(
      <QueryClientProvider client={qc}>
        <Suspense fallback="Loading">
          <Page />
        </Suspense>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(failed.mock.calls.length > 0 || container.querySelector(".ProseMirror")).toBeTruthy());
    expect(failed).not.toHaveBeenCalled();
    body().editor.commands.insertContentAt(1, "Hello");
    await waitFor(() => expect(articlesApi.patch).toHaveBeenCalledWith("a1", { html: "<p>Hello</p>" }), { timeout: 3000 });
    root.unmount();
    container.remove();
  });
});

describe("helpers", () => {
  it("follows only fields that were not touched", () => {
    const base = makeArticle({ tags: ["a"] });
    const fields = {
      title: "Typed",
      excerpt: "Old excerpt",
      metaDescription: "",
      tagsInput: "a",
      category: "",
      author: "",
      featuredImageAlt: "",
    };
    expect(followArticle(fields, base, makeArticle({ title: "Theirs", excerpt: null, tags: ["a", "b"] }))).toEqual({
      ...fields,
      excerpt: "",
      tagsInput: "a, b",
    });
  });

  it("counts an image as something to publish", () => {
    expect(hasContent('<p></p><img src="https://x/y.png">')).toBe(true);
    expect(hasContent("<p>Words</p>")).toBe(true);
    expect(hasContent("<p>&nbsp;</p><p> </p>")).toBe(false);
    expect(hasContent("")).toBe(false);
  });

  it("reads a time without a zone as UTC, whatever the zone of the browser", () => {
    const ago = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();
    const zone = process.env.TZ;
    try {
      for (const tz of ["America/Vancouver", "Asia/Tokyo"]) {
        process.env.TZ = tz;
        expect(new Date().getTimezoneOffset()).not.toBe(0);
        expect(relativeDate(ago(5).replace("Z", ""))).toBe("5m ago");
        expect(relativeDate(ago(180))).toBe("3h ago");
      }
    } finally {
      if (zone === undefined) delete process.env.TZ;
      else process.env.TZ = zone;
    }
  });
});
