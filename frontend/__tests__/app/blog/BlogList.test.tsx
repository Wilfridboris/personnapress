import { describe, it, expect, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";

vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));
const clientState: { activeClientId: string | null; isInitialized: boolean } = {
  activeClientId: "client-1",
  isInitialized: true,
};
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => clientState,
}));
vi.mock("@/lib/api", () => ({
  articlesApi: { list: vi.fn() },
}));
const ARTICLES = [
  { id: "a1", slug: "spring-launch", title: "Spring launch", status: "published", published_at: "2026-06-01T00:00:00Z", updated_at: "2026-06-02T00:00:00Z" },
  { id: "a2", slug: "pricing-notes", title: "Pricing notes", status: "hidden", published_at: "2026-06-03T00:00:00Z", updated_at: "2026-06-04T00:00:00Z" },
];
let mockItems: typeof ARTICLES = ARTICLES;
let mockLoading = false;
vi.mock("@tanstack/react-query", () => ({
  useQuery: () =>
    mockLoading
      ? { data: undefined, isLoading: true, isError: false }
      : { data: { items: mockItems, total: mockItems.length }, isLoading: false, isError: false },
}));

import { BlogList } from "@/app/(app)/blog/blog-list";

describe("BlogList status badges", () => {
  it("shows Published and Hidden with the kit badge", () => {
    const { container } = render(<BlogList />);
    // The list header also has a "Published" column: read the badges only.
    const badges = Array.from(container.querySelectorAll<HTMLElement>("[data-family]"));
    expect(badges.map((b) => b.textContent)).toEqual(["Published", "Hidden"]);
    const [published, hidden] = badges;
    expect(published).toHaveAttribute("data-family", "done");
    expect(hidden).toHaveAttribute("data-family", "waiting");
    expect(hidden).not.toHaveClass("uppercase");
  });
});

describe("BlogList header action", () => {
  it("offers a primary New article that opens the notes page with Article and posts", () => {
    render(<BlogList />);
    const header = screen.getByRole("heading", { level: 1 }).closest("header")!;
    const link = within(header).getByRole("link", { name: "New article" });
    expect(link).toHaveAttribute("href", "/campaigns/new?type=blog_full");
    expect(link).toHaveClass("bg-ink");
    expect(link.querySelector("svg.lucide-plus")).not.toBeNull();
  });
});

describe("BlogList header action while loading", () => {
  it("is hidden until the list has loaded with articles", () => {
    mockLoading = true;
    try {
      const { rerender } = render(<BlogList />);
      expect(screen.queryByRole("link", { name: "New article" })).not.toBeInTheDocument();
      mockLoading = false;
      clientState.isInitialized = false;
      rerender(<BlogList />);
      expect(screen.queryByRole("link", { name: "New article" })).not.toBeInTheDocument();
      clientState.isInitialized = true;
      rerender(<BlogList />);
      expect(screen.getByRole("link", { name: "New article" })).toBeInTheDocument();
    } finally {
      mockLoading = false;
      clientState.isInitialized = true;
    }
  });
});

describe("BlogList empty state", () => {
  it("shows the kit empty state with New article in a dashed box", () => {
    mockItems = [];
    try {
      render(<BlogList />);
      const heading = screen.getByRole("heading", { level: 2, name: "No articles yet." });
      const box = heading.closest("[data-empty-state]");
      expect(box).toHaveAttribute("data-empty-state", "page");
      expect(box).toHaveClass("border-dashed");
      expect(screen.getByText("Articles come from Campaigns with a blog part.")).toBeInTheDocument();
      // Only the empty state's own New article: the header one is hidden.
      const newArticle = screen.getAllByRole("link", { name: "New article" });
      expect(newArticle).toHaveLength(1);
      expect(box).toContainElement(newArticle[0]);
      expect(newArticle[0]).toHaveAttribute("href", "/campaigns/new?type=blog_full");
    } finally {
      mockItems = ARTICLES;
    }
  });
});

describe("BlogList with no client", () => {
  it("asks for a client instead of showing an empty table", () => {
    clientState.activeClientId = null;
    try {
      render(<BlogList />);
      expect(screen.getByRole("heading", { level: 2, name: "No client selected." })).toBeInTheDocument();
      expect(screen.getByText("Choose a client in the sidebar or create one.")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
      expect(screen.queryByText("Title")).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "New article" })).not.toBeInTheDocument();
    } finally {
      clientState.activeClientId = "client-1";
    }
  });
});
