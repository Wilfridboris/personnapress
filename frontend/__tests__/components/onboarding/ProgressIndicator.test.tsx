import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { ProgressIndicator } from "@/components/onboarding/ProgressIndicator";

describe("ProgressIndicator mobile (Story 22.4)", () => {
  it("wraps below md instead of overflowing and keeps the desktop row", () => {
    render(<ProgressIndicator step={2} />);
    const list = screen.getByRole("navigation", { name: "Onboarding progress" }).querySelector("ol")!;
    expect(list).toHaveClass("flex", "items-center", "gap-0");
    expect(list).toHaveClass("max-md:flex-wrap", "max-md:gap-y-1");
  });
});
