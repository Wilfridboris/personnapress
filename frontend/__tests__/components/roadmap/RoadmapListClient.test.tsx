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
const queryItems = vi.hoisted(() => ({ items: [] as unknown[], loading: false }));
vi.mock("@tanstack/react-query", () => ({
  useQuery: () =>
    queryItems.loading
      ? { data: undefined, isLoading: true, isError: false }
      : { data: { items: queryItems.items }, isLoading: false, isError: false },
}));

import { RoadmapListClient } from "@/components/roadmap/RoadmapListClient";

describe("RoadmapListClient", () => {
  afterEach(() => {
    queryItems.items = [];
    queryItems.loading = false;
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

  it("hides the header action while the list is empty: the empty state carries Plan my week", () => {
    render(<RoadmapListClient />);
    expect(screen.queryByRole("link", { name: "Plan a new week" })).not.toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Plan my week" });
    expect(link).toHaveAttribute("href", "/roadmap/new");
    expect(link).toHaveClass("bg-ink", "text-white", "shadow-brutal", "min-h-11");
    expect(screen.getByRole("heading", { level: 2, name: "No week plans yet." })).toBeInTheDocument();
    expect(screen.getByText("Plan a week of posts from one brief.")).toBeInTheDocument();
  });

  it("shows the header Plan a new week as a Button link once there are week plans", () => {
    queryItems.items = [
      { id: "plan-1", status: "ready", week_start_date: "2026-06-01", campaign_count: 3, created_at: "2026-06-01T00:00:00Z" },
    ];
    render(<RoadmapListClient />);
    const link = screen.getByRole("link", { name: "Plan a new week" });
    expect(link).toHaveAttribute("href", "/roadmap/new");
    expect(link).toHaveClass("bg-ink", "text-white", "shadow-brutal", "min-h-11");
    expect(screen.queryByText("No week plans yet.")).not.toBeInTheDocument();
  });

  it("hides the header action when there is no client", () => {
    clientState.activeClientId = null;
    render(<RoadmapListClient />);
    expect(screen.queryByRole("link", { name: "Plan a new week" })).not.toBeInTheDocument();
  });

  it("hides the header action while the client store or the list is loading", () => {
    queryItems.loading = true;
    const { rerender } = render(<RoadmapListClient />);
    expect(screen.queryByRole("link", { name: "Plan a new week" })).not.toBeInTheDocument();
    queryItems.loading = false;
    queryItems.items = [
      { id: "plan-1", status: "ready", week_start_date: "2026-06-01", campaign_count: 3, created_at: "2026-06-01T00:00:00Z" },
    ];
    clientState.isInitialized = false;
    rerender(<RoadmapListClient />);
    expect(screen.queryByRole("link", { name: "Plan a new week" })).not.toBeInTheDocument();
    clientState.isInitialized = true;
    rerender(<RoadmapListClient />);
    expect(screen.getByRole("link", { name: "Plan a new week" })).toBeInTheDocument();
  });
});
