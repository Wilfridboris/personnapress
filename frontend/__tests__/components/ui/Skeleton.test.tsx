import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import {
  Skeleton,
  SkeletonCard,
  SkeletonGroup,
  SkeletonHeader,
  SkeletonRow,
  SkeletonText,
} from "@/components/ui/Skeleton";
import * as kit from "@/components/ui";

describe("Skeleton (Kit 4.9)", () => {
  it("exports every variant from the kit", () => {
    expect(kit.Skeleton).toBe(Skeleton);
    expect(kit.SkeletonGroup).toBe(SkeletonGroup);
    expect(kit.SkeletonText).toBe(SkeletonText);
    expect(kit.SkeletonRow).toBe(SkeletonRow);
    expect(kit.SkeletonCard).toBe(SkeletonCard);
    expect(kit.SkeletonHeader).toBe(SkeletonHeader);
  });

  it("Skeleton is one aria-hidden block that pulses only with motion allowed", () => {
    const { container } = render(<Skeleton className="h-4 w-20" />);
    const block = container.firstElementChild!;
    expect(block).toHaveAttribute("aria-hidden", "true");
    expect(block).toHaveClass("h-4", "w-20", "bg-border", "motion-safe:animate-pulse");
    expect(block).not.toHaveClass("animate-pulse");
  });

  it("SkeletonText draws n lines, hidden from assistive tech", () => {
    const { container } = render(<SkeletonText lines={4} />);
    const text = container.querySelector('[data-skeleton="text"]')!;
    expect(text).toHaveAttribute("aria-hidden", "true");
    expect(text.children).toHaveLength(4);
    expect(text.lastElementChild).toHaveClass("w-3/5");
  });

  it.each([
    [0, 1],
    [-2, 1],
    [Number.NaN, 1],
    [Number.POSITIVE_INFINITY, 1],
    [2.7, 2],
    [0.4, 1],
  ])("SkeletonText turns lines=%s into %s whole line(s)", (lines, expected) => {
    const { container } = render(<SkeletonText lines={lines} />);
    expect(container.querySelector('[data-skeleton="text"]')!.children).toHaveLength(expected);
  });

  it("SkeletonRow has a thumbnail and two lines, and can drop the thumbnail", () => {
    const { container, rerender } = render(<SkeletonRow />);
    const row = container.querySelector('[data-skeleton="row"]')!;
    expect(row).toHaveAttribute("aria-hidden", "true");
    expect(row.querySelector(".size-12")).toBeTruthy();
    expect(row.querySelectorAll(".flex-1 > div")).toHaveLength(2);
    rerender(<SkeletonRow thumbnail={false} />);
    expect(container.querySelector(".size-12")).toBeNull();
  });

  it("SkeletonCard has the Card outline, an optional media block and body lines", () => {
    const { container } = render(<SkeletonCard media lines={2} />);
    const card = container.querySelector('[data-skeleton="card"]')!;
    expect(card).toHaveAttribute("aria-hidden", "true");
    expect(card).toHaveClass("border", "border-border", "bg-white");
    expect(card.querySelector(".aspect-\\[1200\\/630\\]")).toBeTruthy();
    expect(card.querySelector('[data-skeleton="text"]')!.children).toHaveLength(2);
  });

  it("SkeletonHeader has no heading: the page's H1 arrives with the page", () => {
    render(<SkeletonHeader back action />);
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("SkeletonGroup: a role=status Loading line beside, not inside, the aria-busy container", () => {
    const { container } = render(
      <SkeletonGroup label="Analytics" className="space-y-4">
        <SkeletonText />
        <SkeletonRow />
      </SkeletonGroup>
    );
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Loading Analytics");
    expect(status).toHaveClass("sr-only");
    expect(screen.getAllByText(/^Loading/)).toHaveLength(1);

    const group = container.querySelector('[aria-busy="true"]')!;
    expect(group).toHaveClass("space-y-4");
    expect(group.contains(status)).toBe(false);
    expect(status.closest('[aria-busy="true"]')).toBeNull();
    expect(status.nextElementSibling).toBe(group);
    // Everything inside the busy container is hidden from assistive tech.
    for (const child of Array.from(group.children)) {
      expect(child).toHaveAttribute("aria-hidden", "true");
    }
  });

  it("SkeletonGroup can name work that is not a load", () => {
    render(
      <SkeletonGroup label="Campaign" message="Writing the article">
        <SkeletonText />
      </SkeletonGroup>
    );
    expect(screen.getByRole("status")).toHaveTextContent("Writing the article");
    expect(screen.queryByText(/Loading/)).toBeNull();
  });
});
