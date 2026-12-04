import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ArticleEditor } from "@/app/(app)/blog/[id]/article-editor";
import { APIError, articlesApi } from "@/lib/api";
import type { Article } from "@/lib/types";

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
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
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

function renderEditor() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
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
    document.title = "Article | PersonnaPress";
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
    expect(document.title).toBe("Pricing notes | PersonnaPress");
  });

  it("falls back to Untitled article for an empty title", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ title: "  " }) as never);
    renderEditor();
    expect(await screen.findByRole("heading", { level: 1, name: "Untitled article" })).toBeInTheDocument();
    expect(document.title).toBe("Untitled article | PersonnaPress");
  });

  it("names the tab after the saved title and restores the route title on unmount", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle({ title: "Pricing notes" }) as never);
    const { unmount } = renderEditor();
    await screen.findByRole("heading", { level: 1, name: "Pricing notes" });
    expect(document.title).toBe("Pricing notes | PersonnaPress");
    unmount();
    expect(document.title).toBe("Article | PersonnaPress");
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
  });

  it("offers Try again when the article did not load, and loads it again", async () => {
    vi.mocked(articlesApi.get)
      .mockRejectedValueOnce(new APIError("Request failed", "NETWORK_ERROR", 0))
      .mockResolvedValue(makeArticle({ title: "Pricing notes" }) as never);
    renderEditor();
    expect(await screen.findByRole("alert")).toHaveTextContent("This article did not load.");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Pricing notes" })).toBeInTheDocument();
    expect(articlesApi.get).toHaveBeenCalledTimes(2);
  });
});
