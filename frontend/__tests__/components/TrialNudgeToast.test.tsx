import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";

vi.mock("@/hooks/useSubscription", () => ({
  useTrialDaysRemaining: vi.fn(),
}));

const { useTrialDaysRemaining } = await import("@/hooks/useSubscription");

import { TrialNudgeToast } from "@/components/layout/TrialNudgeToast";

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
});

describe("TrialNudgeToast", () => {
  it("shows 4-day copy when daysRemaining is 4", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    render(<TrialNudgeToast />);

    expect(
      screen.getByText(/4 days left on your trial\. Subscribe to keep publishing\./),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Subscribe" })).toBeInTheDocument();
  });

  it("shows urgent copy when daysRemaining is 1", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(1);
    render(<TrialNudgeToast />);

    expect(
      screen.getByText(/1 day left on your trial\. Subscribe now to avoid interruption\./),
    ).toBeInTheDocument();
  });

  it("shows expired copy when daysRemaining is 0", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(0);
    render(<TrialNudgeToast />);

    expect(
      screen.getByText(/Your trial has ended\. Subscribe to keep publishing\./),
    ).toBeInTheDocument();
  });

  it("does not render when daysRemaining is 5", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(5);
    const { container } = render(<TrialNudgeToast />);

    expect(container.firstChild).toBeNull();
  });

  it("does not render when daysRemaining is null (not trialing)", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(null);
    const { container } = render(<TrialNudgeToast />);

    expect(container.firstChild).toBeNull();
  });

  it("does not render when trial_nudge_dismissed is set in sessionStorage", () => {
    sessionStorage.setItem("trial_nudge_dismissed", "1");
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    const { container } = render(<TrialNudgeToast />);

    expect(container.firstChild).toBeNull();
  });

  it("dismiss button sets sessionStorage and removes toast", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    render(<TrialNudgeToast />);

    const dismissBtn = screen.getByRole("button", { name: "Dismiss trial notification" });
    fireEvent.click(dismissBtn);

    expect(sessionStorage.getItem("trial_nudge_dismissed")).toBe("1");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  // Since story 7-4 the Subscribe call to action is a link to the in-app plan
  // picker instead of a billing-portal button; the portal tests (createPortal
  // call, portal error copy, dismiss during an in-flight portal request) covered
  // removed behaviour and are replaced by this one.
  it("subscribe link points to the in-app plan picker", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    render(<TrialNudgeToast />);

    expect(screen.getByRole("link", { name: "Subscribe" })).toHaveAttribute(
      "href",
      "/account#choose-plan",
    );
  });
});
