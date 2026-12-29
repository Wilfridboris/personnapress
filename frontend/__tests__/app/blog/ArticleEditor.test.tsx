import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ArticleEditor, articleChanges } from "@/app/(app)/blog/[id]/article-editor";
import { APIError, articlesApi } from "@/lib/api";
import { BlogEditor } from "@/components/campaigns/BlogEditor";
import { AUTOSAVE_DELAY_MS } from "@/hooks/useAutosave";
import type { Article } from "@/lib/types";

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: () => void }) => unknown) =>
    selector({ addToast: vi.fn() }),
}));

vi.mock("@/lib/api", () => ({
  articlesApi: {
    get: vi.fn(),
    listRevisions: vi.fn().mockResolvedValue({ items: [] }),
    patch: vi.fn(),
    getRevision: vi.fn(),
    restoreRevision: vi.fn(),
  },
  campaignsApi: { get: vi.fn() },
  subscriptionsApi: { getMe: vi.fn().mockResolvedValue({ status: "active" }) },
  imagesApi: { upload: vi.fn() },
  APIError: class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code = "ERROR", status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  },
}));

vi.mock("@/components/campaigns/BlogEditor", () => ({
  BlogEditor: vi.fn(() => null),
  _DOMPURIFY_CONFIG: {},
}));

function makeArticle(overrides: Partial<Article> = {}): Article {
  return {
    id: "article-1",
    client_id: "client-1",
    campaign_id: null,
    slug: "a-post",
    title: "A post",
    html: "<p>Body</p>",
    excerpt: null,
    meta_description: null,
    featured_image_url: null,
    featured_image_alt: null,
    author: null,
    tags: null,
    category: null,
    status: "published",
    reading_time_minutes: 1,
    published_at: "2026-12-01T00:00:00Z",
    scheduled_at: null,
    first_published_at: "2026-12-01T00:00:00Z",
    origin: "app",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

function renderEditor() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: 1 } } });
  return render(
    <QueryClientProvider client={qc}>
      <ArticleEditor articleId="article-1" />
    </QueryClientProvider>,
  );
}

// UX review item 19: the featured image button must not say "Replace" when there is nothing to replace.
describe("ArticleEditor featured image button", () => {
  beforeEach(() => {
    vi.mocked(articlesApi.get).mockReset();
  });

  it("reads Upload image when the article has no featured image", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    renderEditor();

    expect(await screen.findByRole("button", { name: "Upload image" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replace" })).not.toBeInTheDocument();
  });

  it("reads Replace when the article has a featured image", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(
      makeArticle({ featured_image_url: "https://example.com/a.png" }) as never,
    );
    renderEditor();

    expect(await screen.findByRole("button", { name: "Replace" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload image" })).not.toBeInTheDocument();
  });
});

describe("ArticleEditor page header and tab title", () => {
  beforeEach(() => {
    vi.mocked(articlesApi.get).mockReset();
    document.title = "Article | PersonPress";
  });

  it("shows the saved title in the only H1, unchanged while the title is typed", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ title: "Pricing notes" }) as never);
    renderEditor();
    const h1 = await screen.findByRole("heading", { level: 1, name: "Pricing notes" });
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("link", { name: "Back to Blog" })).toHaveAttribute("href", "/articles");

    fireEvent.change(screen.getByRole("textbox", { name: "Article title" }), {
      target: { value: "Pricing notes, edited" },
    });
    expect(h1).toHaveTextContent("Pricing notes");
    expect(h1).not.toHaveTextContent("edited");
    expect(document.title).toBe("Pricing notes | PersonPress");
  });

  it("falls back to Untitled article for an empty title", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ title: "  " }) as never);
    renderEditor();
    expect(await screen.findByRole("heading", { level: 1, name: "Untitled article" })).toBeInTheDocument();
    expect(document.title).toBe("Untitled article | PersonPress");
  });

  it("names the tab after the saved title and restores the route title on unmount", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ title: "Pricing notes" }) as never);
    const { unmount } = renderEditor();
    await screen.findByRole("heading", { level: 1, name: "Pricing notes" });
    expect(document.title).toBe("Pricing notes | PersonPress");
    unmount();
    expect(document.title).toBe("Article | PersonPress");
  });

  it("says the article was not found, with a way back to the Blog", async () => {
    vi.mocked(articlesApi.get).mockRejectedValue(new APIError("Not found", "NOT_FOUND", 404));
    renderEditor();
    expect(
      await screen.findByRole("heading", { level: 1, name: "This article was not found." })
    ).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("link", { name: "Back to Blog" })).toHaveAttribute("href", "/articles");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    // Asking again does not bring it back: it is said at once.
    expect(articlesApi.get).toHaveBeenCalledTimes(1);
  });

  it("offers Try again when the article did not load, and loads it again", async () => {
    vi.mocked(articlesApi.get)
      .mockRejectedValue(new APIError("Request failed", "NETWORK_ERROR", 0));
    renderEditor();
    expect(await screen.findByRole("alert")).toHaveTextContent("This article did not load.");
    // Another failure than a 404 is tried again first.
    expect(articlesApi.get).toHaveBeenCalledTimes(4);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);

    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ title: "Pricing notes" }) as never);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Pricing notes" })).toBeInTheDocument();
    expect(articlesApi.get).toHaveBeenCalledTimes(5);
  });
});

// s22: every field but the slug autosaves; the slug asks first, on leaving the field.
describe("ArticleEditor autosave", () => {
  beforeEach(() => {
    vi.mocked(articlesApi.get).mockReset();
    vi.mocked(articlesApi.patch).mockReset();
  });

  it("has no Save changes button", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    renderEditor();
    await screen.findByRole("heading", { level: 1, name: "A post" });
    expect(screen.queryByRole("button", { name: /save changes/i })).toBeNull();
  });

  it("saves a changed title when the field is left, and says Saved", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    vi.mocked(articlesApi.patch).mockResolvedValue(makeArticle({ title: "New title" }) as never);
    renderEditor();
    const title = await screen.findByRole("textbox", { name: "Article title" });
    fireEvent.change(title, { target: { value: "New title" } });
    fireEvent.blur(title);
    await waitFor(() => expect(articlesApi.patch).toHaveBeenCalledWith("article-1", { title: "New title" }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
  });

  it("saves on its own once typing stops", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    vi.mocked(articlesApi.patch).mockResolvedValue(makeArticle({ title: "Typed" }) as never);
    renderEditor();
    fireEvent.change(await screen.findByRole("textbox", { name: "Article title" }), { target: { value: "Typed" } });
    await waitFor(() => expect(articlesApi.patch).toHaveBeenCalledWith("article-1", { title: "Typed" }), {
      timeout: 2000,
    });
  });

  it("asks before saving a new slug, and puts the old one back on cancel", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    renderEditor();
    const slug = await screen.findByLabelText("Slug");
    fireEvent.change(slug, { target: { value: "new-slug" } });
    fireEvent.blur(slug);
    expect(await screen.findByText("Change the article slug?")).toBeInTheDocument();
    expect(articlesApi.patch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(slug).toHaveValue("a-post"));
    expect(articlesApi.patch).not.toHaveBeenCalled();
  });

  it("saves on blur before the 800 ms wait ends", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    vi.mocked(articlesApi.patch).mockResolvedValue(makeArticle({ excerpt: "Short" }) as never);
    renderEditor();
    const excerpt = await screen.findByLabelText("Excerpt");
    vi.useFakeTimers();
    try {
      fireEvent.change(excerpt, { target: { value: "Short" } });
      act(() => vi.advanceTimersByTime(100));
      expect(articlesApi.patch).not.toHaveBeenCalled();
      await act(async () => {
        fireEvent.blur(excerpt);
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(articlesApi.patch).toHaveBeenCalledTimes(1);
      expect(articlesApi.patch).toHaveBeenCalledWith("article-1", { excerpt: "Short" });
      // The 800 ms timer does not save it again.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(AUTOSAVE_DELAY_MS);
      });
      expect(articlesApi.patch).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("asks before leaving the page while a change is not saved", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    vi.mocked(articlesApi.patch).mockReturnValue(new Promise(() => {}) as never);
    renderEditor();
    const leave = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    const title = await screen.findByRole("textbox", { name: "Article title" });
    expect(leave()).toBe(false);
    fireEvent.change(title, { target: { value: "Typed" } });
    expect(leave()).toBe(true);
  });

  it("asks for article text instead of saving an emptied body", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    renderEditor();
    const title = await screen.findByRole("textbox", { name: "Article title" });
    const props = vi.mocked(BlogEditor).mock.calls.at(-1)?.[0] as { onContentChange?: (empty: boolean) => void };
    act(() => props.onContentChange?.(true));
    expect(screen.getByText("Add article text to save it.")).toBeInTheDocument();
    fireEvent.blur(title);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, AUTOSAVE_DELAY_MS + 100));
    });
    expect(articlesApi.patch).not.toHaveBeenCalled();
    expect(screen.queryByText("Not saved.")).toBeNull();
  });

  it("saves an emptied field as cleared, and says Saved once the article no longer holds it", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ excerpt: "Old excerpt" }) as never);
    vi.mocked(articlesApi.patch).mockResolvedValue(makeArticle({ excerpt: null }) as never);
    renderEditor();
    const excerpt = await screen.findByLabelText("Excerpt");
    await waitFor(() => expect(excerpt).toHaveValue("Old excerpt"));
    fireEvent.change(excerpt, { target: { value: "" } });
    fireEvent.blur(excerpt);
    await waitFor(() => expect(articlesApi.patch).toHaveBeenCalledWith("article-1", { excerpt: "" }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
  });

  it("says Not saved when the article still holds a cleared field", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ excerpt: "Old excerpt" }) as never);
    vi.mocked(articlesApi.patch).mockResolvedValue(makeArticle({ excerpt: "Old excerpt" }) as never);
    const { container } = renderEditor();
    const excerpt = await screen.findByLabelText("Excerpt");
    await waitFor(() => expect(excerpt).toHaveValue("Old excerpt"));
    fireEvent.change(excerpt, { target: { value: "" } });
    fireEvent.blur(excerpt);
    expect(await screen.findByText("A cleared field was not saved. Try again.")).toBeInTheDocument();
    expect(container.querySelector('[data-save-status="error"]')).not.toBeNull();
  });

  it("saves the slug once confirmed", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    vi.mocked(articlesApi.patch).mockResolvedValue(makeArticle({ slug: "new-slug" }) as never);
    renderEditor();
    const slug = await screen.findByLabelText("Slug");
    fireEvent.change(slug, { target: { value: "new-slug" } });
    fireEvent.blur(slug);
    fireEvent.click(await screen.findByRole("button", { name: "Change slug" }));
    await waitFor(() => expect(articlesApi.patch).toHaveBeenCalledWith("article-1", { slug: "new-slug" }));
  });
});

describe("articleChanges", () => {
  const fields = {
    title: "A post",
    excerpt: "",
    metaDescription: "",
    tagsInput: "",
    category: "",
    author: "",
    featuredImageAlt: "",
  };

  it("is empty when nothing changed", () => {
    expect(articleChanges(fields, makeArticle())).toEqual({});
  });

  it("sends trimmed changed values, and never an emptied title", () => {
    expect(
      articleChanges({ ...fields, title: "", excerpt: "  Short  ", tagsInput: "a, b" }, makeArticle()),
    ).toEqual({ excerpt: "Short", tags: ["a", "b"] });
  });

  it("sends an emptied field as cleared", () => {
    const saved = makeArticle({
      excerpt: "Old",
      meta_description: "Meta",
      category: "News",
      author: "Sam",
      featured_image_alt: "A desk",
      tags: ["a", "b"],
    });
    expect(articleChanges({ ...fields, excerpt: "  " }, saved)).toEqual({
      excerpt: "",
      meta_description: "",
      category: "",
      author: "",
      featured_image_alt: "",
      tags: [],
    });
  });

  it("ignores tags that only differ in spacing", () => {
    expect(articleChanges({ ...fields, tagsInput: "a ,b" }, makeArticle({ tags: ["a", "b"] }))).toEqual({});
  });
});
