import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/lib/api", () => ({
  subscriptionsApi: { createCheckout: vi.fn() },
}));

import { PlanPickerClient } from "@/app/(app)/account/PlanPickerClient";

describe("PlanPickerClient", () => {
  it("is a labelled section under the Account page's #choose-plan anchor, not a second anchor", () => {
    const { container } = render(<PlanPickerClient currentTier="growth" />);
    expect(container.querySelector("#choose-plan")).toBeNull();
    expect(screen.getByRole("region", { name: "Choose your plan" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 3, name: "Choose your plan" })).toBeInTheDocument();
    expect(screen.getByText("Current trial")).toBeInTheDocument();
  });

  it("uses token classes, not raw hex", () => {
    const { container } = render(<PlanPickerClient currentTier="growth" />);
    expect(container.innerHTML).not.toMatch(/\[#[0-9A-Fa-f]{6}\]/);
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
