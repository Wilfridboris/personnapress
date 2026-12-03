import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/lib/api", () => ({
  subscriptionsApi: { createCheckout: vi.fn() },
}));

import { PlanPickerClient } from "@/app/(app)/account/PlanPickerClient";

describe("PlanPickerClient", () => {
  it("is the #choose-plan target every upgrade link points to", () => {
    const { container } = render(<PlanPickerClient currentTier="growth" />);
    const section = container.querySelector("section#choose-plan");
    expect(section).not.toBeNull();
    expect(section!.className).toContain("scroll-mt-16");
    expect(section!.className).toContain("md:scroll-mt-0");
    expect(screen.getByText("Current trial")).toBeInTheDocument();
  });

  it("marks no plan as the current trial when there is none", () => {
    render(<PlanPickerClient currentTier={null} />);
    expect(screen.queryByText("Current trial")).not.toBeInTheDocument();
  });

  it("reads Trial ended on the marked plan once the trial has ended", () => {
    render(<PlanPickerClient currentTier="growth" trialEnded />);
    expect(screen.getByText("Trial ended")).toBeInTheDocument();
    expect(screen.queryByText("Current trial")).not.toBeInTheDocument();
  });

  it("writes both plan markers in sentence case", () => {
    render(<PlanPickerClient currentTier="starter" />);
    for (const text of ["Current trial", "Most popular"]) {
      const marker = screen.getByText(text);
      expect(marker).toHaveClass("text-label", "text-graphite");
      expect(marker).not.toHaveClass("uppercase");
    }
  });
});
