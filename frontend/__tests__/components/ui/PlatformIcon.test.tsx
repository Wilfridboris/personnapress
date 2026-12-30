import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { PlatformIcon } from "@/components/ui/PlatformIcon";

describe("PlatformIcon", () => {
  it("shows the Blog icon for the built-in Blog", () => {
    const { container } = render(<PlatformIcon platform="headless" />);
    const svg = container.querySelector("svg");
    expect(svg).toHaveClass("lucide-book-open");
    expect(svg).toHaveAttribute("aria-hidden", "true");
  });

  it("draws YouTube in its own red with a white triangle, and in one colour with the triangle open", () => {
    const { container, rerender } = render(<PlatformIcon platform="youtube" className="size-3.5" color="brand" />);
    const svg = container.querySelector("svg")!;
    expect(svg).toHaveStyle({ fill: "#FF0033" });
    expect(svg.querySelector("polygon")).toHaveAttribute("fill", "#FFFFFF");
    // YouTube asks for a mark at least 12px high; this shape is 0.7 as high as it is wide.
    expect(svg).toHaveClass("size-3.5", "min-h-[18px]", "min-w-[18px]");
    expect(svg).toHaveAttribute("aria-hidden", "true");
    rerender(<PlatformIcon platform="youtube" color="mono" />);
    expect(container.querySelector("svg")).toHaveAttribute("fill", "currentColor");
    expect(container.querySelector("polygon")).toBeNull();
  });

  it("falls back to the link icon for an unknown platform", () => {
    const { container } = render(<PlatformIcon platform="something-new" />);
    expect(container.querySelector("svg")).toHaveClass("lucide-link-2");
  });
});
