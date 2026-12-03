import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: { activeClientId: string }) => unknown) =>
    selector({ activeClientId: "client-1" }),
}));
vi.mock("@/lib/api", () => ({
  roadmapsApi: { list: vi.fn() },
}));
// The empty list: no plans yet for the active client.
vi.mock("@tanstack/react-query", () => ({
  useQuery: () => ({ data: { items: [] }, isLoading: false, isError: false }),
}));

import { RoadmapListClient } from "@/components/roadmap/RoadmapListClient";

describe("RoadmapListClient", () => {
  it("renders both Plan a new week calls to action as Button links to /roadmap/new", () => {
    render(<RoadmapListClient />);
    const links = screen.getAllByRole("link", { name: "Plan a new week" });
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link).toHaveAttribute("href", "/roadmap/new");
      expect(link).toHaveClass("bg-ink", "text-white", "shadow-brutal", "min-h-11");
    }
    expect(screen.getByText("No week plans yet.")).toBeInTheDocument();
  });
});
