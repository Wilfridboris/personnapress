import { describe, it, expect, vi } from "vitest";
import { render } from "@testing-library/react";

vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-1", isInitialized: true }),
}));
vi.mock("@/lib/api", () => ({
  articlesApi: { list: vi.fn() },
}));
vi.mock("@tanstack/react-query", () => ({
  useQuery: () => ({
    data: {
      items: [
        { id: "a1", slug: "spring-launch", title: "Spring launch", status: "published", published_at: "2026-06-01T00:00:00Z", updated_at: "2026-06-02T00:00:00Z" },
        { id: "a2", slug: "pricing-notes", title: "Pricing notes", status: "hidden", published_at: "2026-06-03T00:00:00Z", updated_at: "2026-06-04T00:00:00Z" },
      ],
      total: 2,
    },
    isLoading: false,
    isError: false,
  }),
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
