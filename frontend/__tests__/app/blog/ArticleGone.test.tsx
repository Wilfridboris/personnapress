import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ArticleEditor } from "@/app/(app)/blog/[id]/article-editor";
import { APIError, articlesApi, subscriptionsApi } from "@/lib/api";
import { AUTOSAVE_DELAY_MS } from "@/hooks/useAutosave";
import type { Article } from "@/lib/types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  articlesApi: { get: vi.fn(), listRevisions: vi.fn(), patch: vi.fn(), publish: vi.fn(), schedule: vi.fn() },
  subscriptionsApi: { getMe: vi.fn() },
}));

const article = {
  id: "a1",
  client_id: "client-1",
  campaign_id: null,
  slug: "notes",
  title: "Field notes",
  html: "<p>First text</p>",
  excerpt: "",
  status: "hidden",
  scheduled_at: null,
  first_published_at: null,
  published_at: "2026-12-01T00:00:00",
  origin: "app",
  created_at: "2026-12-01T00:00:00",
  updated_at: "2026-12-01T00:00:00",
} as unknown as Article;
const NOT_FOUND = new APIError("Article not found.", "NOT_FOUND", 404);
const GONE = "This article was deleted somewhere else.";

function open() {
  // The page's own rule for trying again counts, not a test default.
  const qc = new QueryClient({ defaultOptions: { queries: { retryDelay: 1 } } });
  render(
    <QueryClientProvider client={qc}>
      <ArticleEditor articleId="a1" />
    </QueryClientProvider>,
  );
  return qc;
}
const leavingAsks = () => {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(articlesApi.get).mockResolvedValue(article);
  vi.mocked(articlesApi.listRevisions).mockResolvedValue({ items: [] } as never);
  vi.mocked(subscriptionsApi.getMe).mockResolvedValue({ status: "active" } as never);
});
afterEach(() => vi.unstubAllGlobals());

describe("an address without an article", () => {
  it.each([
    ["deleted", NOT_FOUND],
    ["not a valid address", new APIError("Invalid input.", "VALIDATION_ERROR", 422)],
  ])("says so at once: %s", async (_name, err) => {
    vi.mocked(articlesApi.get).mockRejectedValue(err);
    open();
    expect(await screen.findByRole("heading", { name: "This article was not found." })).toBeInTheDocument();
    expect(articlesApi.get).toHaveBeenCalledTimes(1);
  });
});

describe("an article deleted somewhere else while it is open", () => {
  it("keeps the text, offers to copy it, and takes the publishing away", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("ClipboardItem", undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    vi.mocked(articlesApi.patch).mockRejectedValue(NOT_FOUND);
    open();
    const title = await screen.findByRole("textbox", { name: "Article title" });
    expect(screen.getByRole("button", { name: "Publish now" })).toBeInTheDocument();
    fireEvent.change(title, { target: { value: "My title" } });
    expect(await screen.findByText(GONE, undefined, { timeout: AUTOSAVE_DELAY_MS + 2000 })).toBeInTheDocument();
    for (const name of ["Publish now", "Schedule", "Delete article", "Publishing options", "Retry"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.queryByText("Article not found.")).toBeNull();
    expect(title).toHaveValue("My title");
    await waitFor(() => expect(leavingAsks()).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "Copy the text" }));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith("My title\n\nFirst text");
    await waitFor(() => expect(leavingAsks()).toBe(false));
    // Written on since: that is not copied yet.
    fireEvent.change(title, { target: { value: "My other title" } });
    expect(screen.getByRole("button", { name: "Copy the text" })).toBeInTheDocument();
  });

  it("notices it on coming back to the page, without closing the editor", async () => {
    const qc = open();
    await screen.findByRole("textbox", { name: "Article title" });
    vi.mocked(articlesApi.get).mockRejectedValue(NOT_FOUND);
    await act(async () => void (await qc.refetchQueries({ queryKey: ["article", "a1"] })));
    expect(await screen.findByText(GONE)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Article title" })).toHaveValue("Field notes");
  });

  it("notices it when Publish now is refused", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Publish now" }));
    vi.mocked(articlesApi.get).mockRejectedValue(NOT_FOUND);
    vi.mocked(articlesApi.publish).mockRejectedValue(NOT_FOUND);
    expect(await screen.findByText(GONE)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Publish now" })).toBeNull();
  });
});
