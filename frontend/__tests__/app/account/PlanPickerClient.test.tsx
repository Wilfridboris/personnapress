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
});
