import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { InlineAlert } from "@/components/ui/InlineAlert";

describe("InlineAlert", () => {
  it("danger is an alert by default, on danger-muted with a danger border", () => {
    render(<InlineAlert tone="danger">We could not save your settings. Try again.</InlineAlert>);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("We could not save your settings. Try again.");
    expect(alert).toHaveClass("bg-danger-muted", "border-danger");
  });

  it("danger can be quiet with live={false}", () => {
    render(<InlineAlert tone="danger" live={false}>Failed.</InlineAlert>);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("act uses the highlighter and is not announced by default", () => {
    render(<InlineAlert tone="act">Instagram posts need an image.</InlineAlert>);
    const text = screen.getByText("Instagram posts need an image.");
    expect(text.closest(".bg-highlighter")).not.toBeNull();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("a live act or info alert is a polite status", () => {
    render(
      <>
        <InlineAlert tone="act" live>Act now.</InlineAlert>
        <InlineAlert tone="info" live>For your information.</InlineAlert>
      </>
    );
    expect(screen.getAllByRole("status")).toHaveLength(2);
    expect(screen.getByText("For your information.").closest("[role='status']")).toHaveClass("bg-paper", "border-ink");
  });

  it("shows a title and hides the icon from assistive technology", () => {
    render(<InlineAlert tone="danger" title="Approve failed">The plan is not ready yet.</InlineAlert>);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Approve failed");
    expect(alert.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("renders an action as a Button, as a link when given href", () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <InlineAlert tone="danger" action={{ children: "Retry", onClick: onRetry }}>Save failed.</InlineAlert>
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalled();
    rerender(
      <InlineAlert tone="act" action={{ href: "/account#choose-plan", children: "See plans" }}>Limit reached.</InlineAlert>
    );
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
  });

  it("uses no raw red classes", () => {
    const { container } = render(<InlineAlert tone="danger">x</InlineAlert>);
    expect(container.innerHTML).not.toMatch(/(text|bg|border)-red-/);
  });
});
