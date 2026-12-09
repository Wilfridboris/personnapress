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

  it("falls back to the link icon for an unknown platform", () => {
    const { container } = render(<PlatformIcon platform="something-new" />);
    expect(container.querySelector("svg")).toHaveClass("lucide-link-2");
  });
});
