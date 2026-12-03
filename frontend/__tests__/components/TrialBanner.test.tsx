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

// Since story 7-4 the banner no longer opens the Stripe billing portal: the
// Subscribe call to action is a plain link to the in-app plan picker. The old
// portal tests (createPortal call, "Opening..." state) covered removed behaviour.
describe("TrialBanner", () => {
  it("renders when status is trial_expired", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue("trial_expired");
    render(<TrialBanner />);

    expect(
      screen.getByText("Your trial has ended. Subscribe to continue publishing."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Subscribe" })).toBeInTheDocument();
  });

  it("does not render when status is trialing", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue("trialing");
    const { container } = render(<TrialBanner />);
    expect(container.firstChild).toBeNull();
  });

  it("does not render when status is active", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue("active");
    const { container } = render(<TrialBanner />);
    expect(container.firstChild).toBeNull();
  });

  it("does not render when status is null", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue(null);
    const { container } = render(<TrialBanner />);
    expect(container.firstChild).toBeNull();
  });

  it("subscribe link points to the in-app plan picker", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue("trial_expired");
    render(<TrialBanner />);

    expect(screen.getByRole("link", { name: "Subscribe" })).toHaveAttribute(
      "href",
      "/account#choose-plan",
    );
  });

  it("is a labelled region that is not announced as an alert", () => {
    vi.mocked(useSubscriptionStatus).mockReturnValue("trial_expired");
    render(<TrialBanner />);

    const banner = screen.getByRole("region", { name: "Trial expired, upgrade required" });
    expect(banner.tagName).toBe("SECTION");
    expect(banner).not.toHaveAttribute("aria-live");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });
});
