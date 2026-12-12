import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/hooks/useSubscription", () => ({
  useSubscriptionStatus: vi.fn(),
}));

const { useSubscriptionStatus } = await import("@/hooks/useSubscription");

import { TrialBanner } from "@/components/layout/TrialBanner";

beforeEach(() => {
  vi.clearAllMocks();
});

const TRIAL = "Your trial has ended. To keep creating and publishing, choose a plan.";
const PAYMENT = "Your last payment did not go through. Update your payment details to keep creating and publishing.";
const CANCELED = "Your plan is canceled. To keep creating and publishing, choose a plan.";

// s37: one upgrade banner for every blocked plan state.
describe("TrialBanner", () => {
  it.each([
    ["trial_expired", TRIAL, "See plans", "/account#choose-plan"],
    ["past_due", PAYMENT, "Update payment", "/account#billing"],
    ["unpaid", PAYMENT, "Update payment", "/account#billing"],
    ["canceled", CANCELED, "See plans", "/account#choose-plan"],
    ["incomplete_expired", CANCELED, "See plans", "/account#choose-plan"],
    ["paused", CANCELED, "See plans", "/account#choose-plan"],
  ])("for %s, shows its sentence and its action", (status, sentence, label, href) => {
    vi.mocked(useSubscriptionStatus).mockReturnValue(status);
    render(<TrialBanner />);

    expect(screen.getByText(sentence)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", href);
  });

  it.each([["trialing"], ["active"], [null]])("does not render for %s", (status) => {
    vi.mocked(useSubscriptionStatus).mockReturnValue(status);
    const { container } = render(<TrialBanner />);
    expect(container.firstChild).toBeNull();
  });

  it("is a labelled landmark, not a live region, with no dismiss control", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue("past_due");
    render(<TrialBanner />);

    const banner = screen.getByRole("region", { name: "Plan" });
    expect(banner.tagName).toBe("SECTION");
    expect(banner).not.toHaveAttribute("aria-live");
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("uses the act family (highlighter fill, ink border) and no raw hex", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue("canceled");
    render(<TrialBanner />);

    const banner = screen.getByRole("region", { name: "Plan" });
    expect(banner.className).toContain("bg-highlighter");
    expect(banner.className).toContain("border-ink");
    expect(banner.className).not.toMatch(/#[0-9a-f]{3,6}/i);
  });
});
