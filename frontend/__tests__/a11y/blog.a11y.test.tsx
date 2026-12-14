import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

// Batch 15 (s43): WCAG 2.2 AA axe check for the Blog list in its main states.

let search = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/articles",
  useSearchParams: () => search,
  redirect: vi.fn(),
}));
// The route's server page only checks the session cookie.
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (name === "session" ? { value: "session-token" } : undefined) }),
}));

const clientState: { activeClientId: string | null; isInitialized: boolean } = {
  activeClientId: "client-1",
  isInitialized: true,
};
vi.mock("@/lib/stores/useClientStore", () => ({ useClientStore: () => clientState }));
vi.mock("@/lib/api", () => ({ articlesApi: { list: vi.fn() } }));

const ARTICLES = [
  {
    id: "a1",
    slug: "spring-launch",
    title: "Spring launch",
    status: "published",
    published_at: "2026-06-01T09:00:00",
    updated_at: "2026-06-02T09:00:00",
    featured_image_url: "https://cdn.example.com/spring.jpg",
    featured_image_alt: "Blossom on a branch",
    live_url: "https://blog.example.com/spring-launch",
  },
  {
    id: "a2",
    slug: "pricing-notes",
    title: "Pricing notes",
    status: "hidden",
    published_at: "2026-06-03T09:00:00",
    updated_at: "2026-06-04T09:00:00",
    featured_image_url: null,
    featured_image_alt: null,
    live_url: "https://blog.example.com/pricing-notes",
  },
];
let mockItems = ARTICLES;
let mockTotal: number | null = null;
let mockLoading = false;
let mockError = false;
vi.mock("@tanstack/react-query", () => ({
  useQuery: () => {
    if (mockLoading) return { data: undefined, isLoading: true, isError: false, refetch: vi.fn() };
    if (mockError) return { data: undefined, isLoading: false, isError: true, refetch: vi.fn() };
    return { data: { items: mockItems, total: mockTotal ?? mockItems.length }, isLoading: false, isError: false, refetch: vi.fn() };
  },
}));

import ArticlesPage from "@/app/(app)/articles/page";
import { AppMain } from "@/components/layout/AppShell";

/** The real route: its async server page, inside the app's <main>. */
async function renderPage() {
  const page = await ArticlesPage();
  return render(<AppMain>{page}</AppMain>);
}

beforeEach(() => {
  search = new URLSearchParams();
  mockItems = ARTICLES;
  mockTotal = null;
  mockLoading = false;
  mockError = false;
  clientState.activeClientId = "client-1";
  clientState.isInitialized = true;
});

describe("Blog a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("loaded with articles over several pages", async () => {
    mockTotal = 45;
    const { container } = await renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Blog" })).toBeInTheDocument();
    expect(screen.getByText("Spring launch")).toBeInTheDocument();
    expect(screen.getByText("Pricing notes")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Pages" })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("no search results", async () => {
    search = new URLSearchParams("q=zzz");
    mockItems = [];
    const { container } = await renderPage();
    expect(screen.getByText("No articles match this search.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("empty: no articles yet", async () => {
    mockItems = [];
    const { container } = await renderPage();
    expect(screen.getByText("No articles yet.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("no client selected", async () => {
    clientState.activeClientId = null;
    const { container } = await renderPage();
    expect(screen.getByText("No client selected.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("loading", async () => {
    mockLoading = true;
    const { container } = await renderPage();
    expect(screen.getByRole("status")).toHaveTextContent("Loading Blog");
    await expectNoSeriousViolations(container);
  });

  it("error", async () => {
    mockError = true;
    const { container } = await renderPage();
    expect(screen.getByText("The articles could not be loaded. Check your connection and try again.")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });
});
