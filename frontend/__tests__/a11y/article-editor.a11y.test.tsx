import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Article } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

// Batch 15 (s43): WCAG 2.2 AA axe check for the article editor: open with
// history, with each dialog open, not found and not loaded.

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/articles/article-1",
  redirect: vi.fn(),
}));
// The route's server page only checks the session cookie.
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (name === "session" ? { value: "session-token" } : undefined) }),
}));
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: () => void }) => unknown) => selector({ addToast: vi.fn() }),
}));
vi.mock("@/lib/api", () => ({
  articlesApi: {
    get: vi.fn(),
    listRevisions: vi.fn(),
    patch: vi.fn(),
    getRevision: vi.fn(),
    restoreRevision: vi.fn(),
  },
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

// The real editor toolbar renders; only TipTap's editing surface is a stand-in.
const mockChain = new Proxy({}, { get: (_t, key) => (key === "run" ? vi.fn() : () => mockChain) });
const mockEditor = {
  chain: () => mockChain,
  isActive: () => false,
  can: () => ({ undo: () => true }),
  getHTML: () => "<p>Body</p>",
  getAttributes: () => ({}),
  isEmpty: false,
  destroy: vi.fn(),
  on: vi.fn(),
  off: vi.fn(),
  state: { selection: { from: 0 }, doc: { nodeAt: () => null } },
};
vi.mock("@tiptap/react", () => ({
  useEditor: () => mockEditor,
  useEditorState: ({ selector }: { selector: (ctx: { editor: typeof mockEditor }) => unknown }) =>
    selector({ editor: mockEditor }),
  EditorContent: () => (
    <div className="tiptap ProseMirror" role="textbox" aria-multiline="true" aria-label="Article text" contentEditable suppressContentEditableWarning>
      <p>Body</p>
    </div>
  ),
}));
vi.mock("@tiptap/starter-kit", () => ({ default: { configure: () => ({}) } }));
vi.mock("@tiptap/extension-link", () => ({ default: { configure: () => ({}) } }));
vi.mock("@tiptap/extension-image", () => ({ default: { configure: () => ({}) } }));

import ArticleEditorPage from "@/app/(app)/articles/[id]/page";
import { AppMain } from "@/components/layout/AppShell";
import { APIError, articlesApi } from "@/lib/api";

function makeArticle(overrides: Partial<Article> = {}): Article {
  return {
    id: "article-1",
    client_id: "client-1",
    campaign_id: null,
    slug: "a-post",
    title: "A post",
    html: "<p>Body</p>",
    excerpt: "Short summary",
    meta_description: "What search engines show",
    featured_image_url: "https://example.com/a.png",
    featured_image_alt: "A desk with a laptop",
    author: "Ada",
    tags: ["launch", "spring"],
    category: "News",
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

const REVISIONS = Array.from({ length: 7 }, (_, i) => ({
  revision_number: 7 - i,
  source: (["edit", "restore", "initial"] as const)[i % 3],
  created_at: "2026-12-01T00:00:00Z",
}));

/** The real route: its async server page, inside the app's <main>. */
async function renderEditor() {
  const page = await ArticleEditorPage({ params: Promise.resolve({ id: "article-1" }) });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: 1 } } });
  return render(
    <QueryClientProvider client={qc}>
      <AppMain>{page}</AppMain>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(articlesApi.get).mockReset();
  vi.mocked(articlesApi.listRevisions).mockResolvedValue({ items: REVISIONS } as never);
  vi.mocked(articlesApi.getRevision).mockResolvedValue({
    ...makeArticle({ title: "An older title" }),
    revision_number: 5,
    source: "edit",
  } as never);
});

describe("Article editor a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("not published yet, with the time picker open and then the delete question", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(
      makeArticle({ status: "hidden", first_published_at: null }) as never,
    );
    const { container } = await renderEditor();
    fireEvent.click(await screen.findByRole("button", { name: "Schedule" }));
    expect(screen.getByRole("button", { name: "Tomorrow 9 AM" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
    fireEvent.click(screen.getByRole("button", { name: "Delete article" }));
    expect(screen.getByRole("dialog", { name: "Delete this article?" })).toBeInTheDocument();
    await expectNoSeriousViolations(document.body);
  });

  it("scheduled, and held by its Campaign", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(
      makeArticle({
        status: "hidden",
        first_published_at: null,
        origin: "campaign",
        campaign_id: "c1",
        campaign_status: "pending_approval",
        scheduled_at: "2099-01-05T09:00:00",
      }) as never,
    );
    const { container } = await renderEditor();
    expect(await screen.findByRole("link", { name: "Review the Campaign" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("open with a featured image and the full history", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    const { container } = await renderEditor();
    fireEvent.click(await screen.findByRole("button", { name: "Show all 7 revisions" }));
    expect(screen.getByRole("img", { name: "Current featured image" })).toBeInTheDocument();
    for (let n = 1; n <= 7; n++) expect(screen.getByRole("button", { name: `Preview revision ${n}` })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("open without a featured image, hidden, no history", async () => {
    vi.mocked(articlesApi.listRevisions).mockResolvedValue({ items: [] } as never);
    vi.mocked(articlesApi.get).mockResolvedValue(
      makeArticle({ featured_image_url: null, featured_image_alt: null, status: "hidden" }) as never,
    );
    const { container } = await renderEditor();
    await screen.findByRole("button", { name: "Upload image" });
    expect(screen.queryByRole("button", { name: /^Preview revision/ })).toBeNull();
    await expectNoSeriousViolations(container);
  });

  it("with the revision preview open", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    await renderEditor();
    fireEvent.click(await screen.findByRole("button", { name: "Preview revision 5" }));
    await screen.findByRole("heading", { name: "An older title" });
    // The revision source in words, not the raw API value.
    expect(screen.getByRole("dialog", { name: "Revision 5, edited" })).toBeInTheDocument();
    await expectNoSeriousViolations(document.body);
  });

  it("with the restore confirmation open", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    await renderEditor();
    fireEvent.click(await screen.findByRole("button", { name: "Restore revision 5" }));
    await screen.findByRole("dialog", { name: "Restore this revision?" });
    await expectNoSeriousViolations(document.body);
  });

  it("with the slug confirmation open", async () => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    await renderEditor();
    const slug = await screen.findByLabelText(/slug/i);
    fireEvent.change(slug, { target: { value: "a-new-post" } });
    fireEvent.blur(slug);
    await screen.findByRole("dialog", { name: "Change the article slug?" });
    await expectNoSeriousViolations(document.body);
  });

  it("not found", async () => {
    vi.mocked(articlesApi.get).mockRejectedValue(new APIError("Not found", "NOT_FOUND", 404));
    const { container } = await renderEditor();
    await screen.findByRole("heading", { level: 1, name: "This article was not found." });
    await expectNoSeriousViolations(container);
  });

  it("did not load", async () => {
    vi.mocked(articlesApi.get).mockRejectedValue(new APIError("Request failed", "NETWORK_ERROR", 0));
    const { container } = await renderEditor();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This article did not load. Check your connection and try again.",
    );
    await expectNoSeriousViolations(container);
  });
});

describe("revision labels", () => {
  it.each([
    ["edit", "Revision 5, edited"],
    ["initial", "Revision 5, first version"],
    ["restore", "Revision 5, restored"],
  ])("names a %s revision in words", async (source, title) => {
    vi.mocked(articlesApi.get).mockResolvedValue(makeArticle() as never);
    vi.mocked(articlesApi.getRevision).mockResolvedValue({
      ...makeArticle({ title: "An older title" }),
      revision_number: 5,
      source,
    } as never);
    await renderEditor();
    fireEvent.click(await screen.findByRole("button", { name: "Preview revision 5" }));
    const dialog = await screen.findByRole("dialog", { name: title });
    expect(within(dialog).queryByText(source, { exact: true })).toBeNull();
  });
});
