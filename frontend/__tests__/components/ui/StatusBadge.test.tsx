import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { StatusBadge } from "@/components/ui/StatusBadge";

function badge(container: HTMLElement) {
  return container.firstElementChild as HTMLElement;
}

describe("StatusBadge", () => {
  it("renders the label in sentence case with no role", () => {
    const { container } = render(<StatusBadge domain="campaign" status="needs_review" />);
    const el = badge(container);
    expect(el.tagName).toBe("SPAN");
    expect(el).toHaveTextContent("Needs review");
    expect(el).not.toHaveAttribute("role");
    expect(el).not.toHaveAttribute("aria-live");
    expect(el).not.toHaveClass("uppercase");
    expect(el).toHaveClass("text-label", "px-2", "rounded-[2px]");
  });

  it("renders the detail after the label", () => {
    render(<StatusBadge domain="campaign" status="scheduled" detail="Thu 18 Jun, 9:00 AM" />);
    expect(screen.getByText("Scheduled").parentElement).toHaveTextContent("Scheduled, Thu 18 Jun, 9:00 AM");
  });

  it.each([
    ["campaign", "needs_review", ["bg-highlighter", "border-solid", "border-ink", "text-ink"]],
    ["campaign", "writing", ["bg-paper", "border-dashed", "border-ink", "text-ink"]],
    ["campaign", "approved", ["bg-white", "border-solid", "border-ink", "text-ink"]],
    ["campaign", "published", ["bg-success", "text-white"]],
    ["campaign", "failed", ["bg-danger", "text-white"]],
    ["campaign", "rejected", ["bg-transparent", "border-border", "text-graphite"]],
    ["campaign", "partly_published", ["bg-white", "border-danger", "text-danger"]],
  ] as const)("styles %s %s by family", (domain, status, classes) => {
    const { container } = render(<StatusBadge domain={domain} status={status} />);
    expect(badge(container)).toHaveClass(...classes);
  });

  it("spins the Moving icon only when motion is allowed", () => {
    const { container } = render(<StatusBadge domain="plan" status="writing" />);
    const icon = container.querySelector("svg");
    expect(icon).not.toBeNull();
    expect(icon).toHaveClass("motion-safe:animate-spin", "size-3");
    expect(icon).not.toHaveClass("animate-spin");
    expect(icon).toHaveAttribute("aria-hidden", "true");
  });

  it("strikes through the Closed label only, and not plain Closed entries", () => {
    render(<StatusBadge domain="campaign" status="rejected" detail="by you" />);
    expect(screen.getByText("Rejected")).toHaveClass("line-through");
    expect(screen.getByText("Rejected").parentElement).not.toHaveClass("line-through");

    render(<StatusBadge domain="post" status="not_included" />);
    expect(screen.getByText("Not included")).not.toHaveClass("line-through");
    render(<StatusBadge domain="subscription" status="canceled" />);
    expect(screen.getByText("Canceled")).not.toHaveClass("line-through");
  });

  it("uses the article icons and labels", () => {
    const { container } = render(<StatusBadge domain="article" status="hidden" />);
    expect(badge(container)).toHaveTextContent("Hidden");
    expect(container.querySelector("svg.lucide-eye-off")).not.toBeNull();
  });

  it("renders 22px by default and 26px at md", () => {
    const { container: sm } = render(<StatusBadge domain="campaign" status="approved" />);
    expect(badge(sm)).toHaveClass("h-[22px]");
    const { container: md } = render(<StatusBadge domain="campaign" status="approved" size="md" />);
    expect(badge(md)).toHaveClass("h-[26px]");
  });

  it("writes the detail after a comma with no space before it", () => {
    const { container } = render(<StatusBadge domain="campaign" status="scheduled" detail="Thu 18 Jun 2026, 9:00 AM" />);
    expect(badge(container)?.textContent).toBe("Scheduled, Thu 18 Jun 2026, 9:00 AM");
  });

  it("breaks over two lines instead of being cut off in a narrow place", () => {
    const { container } = render(<StatusBadge domain="campaign" status="needs_review" wrap />);
    expect(badge(container)).not.toHaveClass("whitespace-nowrap");
    expect(badge(container)).not.toHaveClass("h-[22px]");
    expect(badge(container)).toHaveClass("max-w-full");
  });

  it("renders nothing for an unknown key", () => {
    const { container } = render(<StatusBadge domain="campaign" status="pr_open" />);
    expect(container).toBeEmptyDOMElement();
  });
});
