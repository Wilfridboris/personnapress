import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

vi.mock("@/lib/api", () => ({
  subscriptionsApi: { createCheckout: vi.fn() },
}));

import { PlanPickerClient } from "@/app/(app)/account/PlanPickerClient";
import { subscriptionsApi } from "@/lib/api";
import { PLANS, SHARED_FEATURES, planLimitLines } from "@/components/marketing/plans.data";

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

  it("builds every plan card from plans.data, without Priority support", () => {
    const { container } = render(<PlanPickerClient currentTier={null} />);
    for (const plan of PLANS) {
      const list = screen.getByRole("list", { name: `${plan.name} plan features` });
      const card = list.closest("article") as HTMLElement;
      expect(within(card).getByRole("heading", { level: 4, name: plan.name })).toBeInTheDocument();
      expect(card.textContent).toContain(`$${plan.price}`);
      expect(card.textContent).toContain(plan.description);
      for (const line of planLimitLines(plan)) expect(list.textContent).toContain(line);
    }
    const starter = screen.getByRole("list", { name: "Starter plan features" });
    for (const feature of SHARED_FEATURES) expect(starter.textContent).toContain(feature);
    expect(screen.getByRole("list", { name: "Agency plan features" }).textContent).toContain("Everything in Growth");
    expect(container.textContent).not.toMatch(/Priority support/);
  });

  it("starts Stripe checkout for the chosen plan and disables every button meanwhile", async () => {
    vi.mocked(subscriptionsApi.createCheckout).mockReturnValue(new Promise(() => {}));
    render(<PlanPickerClient currentTier="growth" />);
    fireEvent.click(screen.getByRole("button", { name: "Subscribe to Agency" }));
    expect(subscriptionsApi.createCheckout).toHaveBeenCalledWith("agency");
    expect(await screen.findByRole("button", { name: "Processing..." })).toBeDisabled();
    for (const name of ["Subscribe to Starter", "Subscribe to Growth"]) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
  });

  it("shows the checkout error and re-enables the buttons", async () => {
    vi.mocked(subscriptionsApi.createCheckout).mockRejectedValue(new Error("Checkout is unavailable."));
    render(<PlanPickerClient currentTier="growth" />);
    fireEvent.click(screen.getByRole("button", { name: "Subscribe to Starter" }));
    expect(await screen.findByText("Checkout is unavailable.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Subscribe to Starter" })).toBeEnabled();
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
