import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";

const clientState = vi.hoisted(() => ({ activeClientId: "client-1" as string | null, isInitialized: true }));
vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: (selector: (s: { activeClientId: string | null; isInitialized: boolean }) => unknown) =>
    selector(clientState),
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
    clientState.activeClientId = "client-1";
    clientState.isInitialized = true;
  });

  it("asks for a client when none is selected, and waits while clients load", () => {
    clientState.activeClientId = null;
    clientState.isInitialized = false;
    const { rerender } = render(<RoadmapListClient />);
    expect(screen.queryByText("No client selected.")).not.toBeInTheDocument();

    clientState.isInitialized = true;
    rerender(<RoadmapListClient />);
    expect(screen.getByRole("heading", { level: 2, name: "No client selected." })).toBeInTheDocument();
    expect(screen.getByText("Choose a client in the sidebar or create one.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
    expect(screen.queryByText("No week plans yet.")).not.toBeInTheDocument();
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

  it("renders the header and empty-state calls to action as Button links to /roadmap/new", () => {
    render(<RoadmapListClient />);
    const links = [
      screen.getByRole("link", { name: "Plan a new week" }),
      screen.getByRole("link", { name: "Plan my week" }),
    ];
    for (const link of links) {
      expect(link).toHaveAttribute("href", "/roadmap/new");
      expect(link).toHaveClass("bg-ink", "text-white", "shadow-brutal", "min-h-11");
    }
    expect(screen.getByRole("heading", { level: 2, name: "No week plans yet." })).toBeInTheDocument();
    expect(screen.getByText("Plan a week of posts from one brief.")).toBeInTheDocument();
  });
});
