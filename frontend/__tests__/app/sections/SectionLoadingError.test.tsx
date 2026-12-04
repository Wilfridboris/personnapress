import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import AnalyticsLoading from "@/app/(app)/analytics/loading";
import CalendarLoading from "@/app/(app)/calendar/loading";
import RoadmapError from "@/app/(app)/roadmap/error";
import DashboardError from "@/app/(app)/dashboard/error";
import AppError from "@/app/(app)/error";

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("section loading.tsx", () => {
  it("Analytics: a page-shaped skeleton with one Loading Analytics for screen readers", () => {
    const { container } = render(<AnalyticsLoading />);
    expect(container.querySelector('[aria-busy="true"]')).toBeTruthy();
    expect(screen.getByRole("status")).toHaveTextContent("Loading Analytics");
    expect(screen.getAllByText(/Loading/)).toHaveLength(1);
    expect(screen.queryByRole("heading")).toBeNull();
    expect(container.querySelector('[data-skeleton="header"]')).toBeTruthy();
  });

  it("Calendar: six weeks of day cells", () => {
    const { container } = render(<CalendarLoading />);
    expect(container.querySelector(".grid-cols-7")!.children).toHaveLength(42);
    expect(screen.getByRole("status")).toHaveTextContent("Loading Calendar");
  });
});

describe("section error.tsx", () => {
  it("Plan My Week: ErrorState wired to unstable_retry, no error text", () => {
    const retry = vi.fn();
    const error = Object.assign(new Error("boom: secret detail"), { digest: "d1" });
    const { container } = render(<RoadmapError error={error} unstable_retry={retry} />);
    expect(screen.getByRole("heading", { level: 2, name: "This page did not load." })).toHaveFocus();
    expect(screen.getByRole("link", { name: "Go to Dashboard" })).toHaveAttribute("href", "/dashboard");
    expect(container).not.toHaveTextContent("secret detail");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("Dashboard: no Go to Dashboard, which would reload the failing route", () => {
    const retry = vi.fn();
    render(<DashboardError error={new Error("x")} unstable_retry={retry} />);
    expect(screen.queryByRole("link", { name: "Go to Dashboard" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("app catch-all: the same ErrorState for routes without their own", () => {
    render(<AppError error={new Error("x")} unstable_retry={() => {}} />);
    expect(screen.getByRole("heading", { level: 2, name: "This page did not load." })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Dashboard" })).toBeInTheDocument();
  });
});
