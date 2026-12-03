import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: { activeClientId: string }) => unknown) =>
    selector({ activeClientId: "client-1" }),
}));
vi.mock("@/lib/api", () => ({
  roadmapsApi: { list: vi.fn() },
}));
// Default: the empty list, no plans yet for the active client.
const queryItems = vi.hoisted(() => ({ items: [] as unknown[] }));
vi.mock("@tanstack/react-query", () => ({
  useQuery: () => ({ data: { items: queryItems.items }, isLoading: false, isError: false }),
}));

import { RoadmapListClient } from "@/components/roadmap/RoadmapListClient";

describe("RoadmapListClient", () => {
  afterEach(() => {
    queryItems.items = [];
  });

  it("labels week plans with the status set", () => {
    queryItems.items = ["ready", "generating", "approved", "failed"].map((status, i) => ({
      id: `plan-${i}`,
      status,
      week_start_date: `2026-06-0${i + 1}`,
      campaign_count: 3,
      created_at: "2026-06-01T00:00:00Z",
    }));
    render(<RoadmapListClient />);
    for (const label of ["Needs review", "Writing", "Approved", "Failed"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.queryByText("Scheduled")).not.toBeInTheDocument();
  });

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
