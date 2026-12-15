import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BrandLogo, BrandMark } from "@/components/brand/BrandMark";

describe("BrandMark", () => {
  it("stands alone as an image named PersonPress and fills with currentColor", () => {
    const { container } = render(<BrandMark title="PersonPress" className="size-8" />);
    const mark = screen.getByRole("img", { name: "PersonPress" });
    expect(mark.getAttribute("fill")).toBe("currentColor");
    expect(mark).toHaveClass("size-8");
    // Two point-symmetric pieces, no hard-coded colour on either.
    const paths = container.querySelectorAll("path");
    expect(paths).toHaveLength(2);
    paths.forEach((path) => expect(path.getAttribute("fill")).toBeNull());
    expect(paths[1].getAttribute("transform")).toBe("rotate(180 50 50)");
  });

  it("is decorative without a title", () => {
    const { container } = render(<BrandMark />);
    expect(screen.queryByRole("img")).toBeNull();
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });
});

describe("BrandLogo", () => {
  it("shows the PersonPress wordmark beside a decorative mark", () => {
    const { container } = render(<BrandLogo />);
    expect(screen.getByText("PersonPress")).toBeInTheDocument();
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("gives a wrapping link the accessible name it is labelled with", () => {
    render(
      <a href="/dashboard" aria-label="PersonPress home">
        <BrandLogo />
      </a>,
    );
    expect(screen.getByRole("link", { name: "PersonPress home" })).toHaveAttribute("href", "/dashboard");
  });
});
