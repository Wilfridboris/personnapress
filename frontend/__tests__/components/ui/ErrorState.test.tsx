import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { ErrorState, SectionError } from "@/components/ui/ErrorState";
import * as kit from "@/components/ui";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ErrorState (Kit 4.9)", () => {
  it("is exported from the kit", () => {
    expect(kit.ErrorState).toBe(ErrorState);
    expect(kit.SectionError).toBe(SectionError);
  });

  it("moves focus to its H2 on mount so screen readers read it", () => {
    render(<ErrorState onRetry={() => {}} />);
    const heading = screen.getByRole("heading", { level: 2, name: "This page did not load." });
    expect(heading).toHaveAttribute("tabindex", "-1");
    expect(heading).toHaveFocus();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });

  it("escape={null} hides the way out, for the Dashboard's own error screen", () => {
    render(<ErrorState onRetry={() => {}} escape={null} />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("can point the way out somewhere else", () => {
    render(<ErrorState onRetry={() => {}} escape={{ href: "/campaigns", label: "Go to Campaigns" }} />);
    expect(screen.getByRole("link", { name: "Go to Campaigns" })).toHaveAttribute("href", "/campaigns");
    expect(screen.queryByRole("link", { name: "Go to Dashboard" })).toBeNull();
  });

  it("SectionError wires unstable_retry to Try again and keeps Go to Dashboard", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const retry = vi.fn();
    render(<SectionError error={new Error("x")} unstable_retry={retry} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("link", { name: "Go to Dashboard" })).toHaveAttribute("href", "/dashboard");
  });

  it("shows the H2, Try again and Go to Dashboard", () => {
    render(<ErrorState onRetry={() => {}} />);
    expect(screen.getByRole("heading", { level: 2, name: "This page did not load." })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Dashboard" })).toHaveAttribute("href", "/dashboard");
  });

  it("Try again calls the retry", () => {
    const onRetry = vi.fn();
    render(<ErrorState onRetry={onRetry} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("never renders the error's message, digest or stack", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const error = Object.assign(new Error("relation campaigns does not exist"), { digest: "abc123digest" });
    error.stack = "Error: relation campaigns does not exist\n    at getCampaigns (server.js:12:3)";
    const { container } = render(<ErrorState onRetry={() => {}} error={error} />);
    expect(container).not.toHaveTextContent("relation campaigns");
    expect(container).not.toHaveTextContent("abc123digest");
    expect(container).not.toHaveTextContent("server.js");
    expect(console.error).toHaveBeenCalledWith(error);
  });

  it("shows a plain line when one is given", () => {
    render(<ErrorState onRetry={() => {}} description="Your Campaigns could not be loaded." />);
    expect(screen.getByText("Your Campaigns could not be loaded.")).toHaveClass("text-graphite");
  });

  it("says the browser is offline when it is", () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    render(<ErrorState onRetry={() => {}} />);
    expect(screen.getByText("You are offline. Check your connection, then try again.")).toBeInTheDocument();
  });

  it("has no extra line when online and nothing is known", () => {
    const { container } = render(<ErrorState onRetry={() => {}} />);
    expect(container.querySelectorAll("p")).toHaveLength(0);
  });
});
