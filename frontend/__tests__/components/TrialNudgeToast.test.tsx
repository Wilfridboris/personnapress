import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, act } from "@testing-library/react";

vi.mock("@/hooks/useSubscription", () => ({
  useTrialDaysRemaining: vi.fn(),
}));

const { useTrialDaysRemaining } = await import("@/hooks/useSubscription");

import { TrialNudgeToast, TRIAL_NUDGE_STORAGE_KEY } from "@/components/layout/TrialNudgeToast";
import { ToastContainer } from "@/components/ui/Toast";
import { toastDuration, useUIStore } from "@/lib/stores/useUIStore";

function renderNudge() {
  return render(
    <>
      <TrialNudgeToast />
      <ToastContainer />
    </>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  useUIStore.setState({ toasts: [] });
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 11, 3, 9, 0));
});

afterEach(() => {
  vi.useRealTimers();
});

describe("TrialNudgeToast", () => {
  it("shows 4-day copy as an info toast with See plans", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    const { container } = renderNudge();

    const message = screen.getByText("4 days left on your trial. Subscribe to keep publishing.");
    const toast = message.closest("[data-toast-id]");
    expect(toast).toHaveAttribute("data-toast-type", "info");
    // Polite status region, not a second toast system.
    expect(screen.getByRole("status")).toContainElement(message);
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
    expect(screen.queryByText("Subscribe", { selector: "a" })).not.toBeInTheDocument();
    expect(container.querySelector(".bg-\\[\\#111111\\]")).toBeNull();
  });

  it("shows urgent copy when daysRemaining is 1", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(1);
    renderNudge();
    expect(
      screen.getByText("1 day left on your trial. Subscribe now to avoid interruption."),
    ).toBeInTheDocument();
  });

  it("shows expired copy when daysRemaining is 0", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(0);
    renderNudge();
    expect(screen.getByText("Your trial has ended. Subscribe to keep publishing.")).toBeInTheDocument();
  });

  it("shows nothing when daysRemaining is 5", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(5);
    renderNudge();
    expect(useUIStore.getState().toasts).toHaveLength(0);
    expect(localStorage.getItem(TRIAL_NUDGE_STORAGE_KEY)).toBeNull();
  });

  it("shows nothing when not trialing", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(null);
    renderNudge();
    expect(useUIStore.getState().toasts).toHaveLength(0);
  });

  it("renders nothing itself", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    const { container } = render(<TrialNudgeToast />);
    expect(container.firstChild).toBeNull();
  });

  it("shows once per calendar day across page loads, then again the next day", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    const first = renderNudge();
    expect(useUIStore.getState().toasts).toHaveLength(1);
    expect(localStorage.getItem(TRIAL_NUDGE_STORAGE_KEY)).toBe("2026-12-03|days");
    first.unmount();

    // Second load the same day.
    act(() => useUIStore.setState({ toasts: [] }));
    const second = renderNudge();
    expect(useUIStore.getState().toasts).toHaveLength(0);
    second.unmount();

    // Next day.
    vi.setSystemTime(new Date(2026, 11, 4, 8, 0));
    vi.mocked(useTrialDaysRemaining).mockReturnValue(3);
    renderNudge();
    expect(screen.getByText("3 days left on your trial. Subscribe to keep publishing.")).toBeInTheDocument();
    expect(localStorage.getItem(TRIAL_NUDGE_STORAGE_KEY)).toBe("2026-12-04|days");
  });

  it("keeps the trial has ended toast until it is dismissed", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(0);
    renderNudge();
    const [toast] = useUIStore.getState().toasts;
    expect(toast.duration).toBeNull();
    expect(toastDuration(toast)).toBeNull();
  });

  it("lets a days-left reminder close on its own", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(2);
    renderNudge();
    expect(toastDuration(useUIStore.getState().toasts[0])).toBe(6000);
  });

  it("shows the ended reminder the same day a days-left one was shown, but only once", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(1);
    renderNudge().unmount();
    act(() => useUIStore.setState({ toasts: [] }));

    vi.mocked(useTrialDaysRemaining).mockReturnValue(0);
    const second = renderNudge();
    expect(screen.getByText("Your trial has ended. Subscribe to keep publishing.")).toBeInTheDocument();
    expect(localStorage.getItem(TRIAL_NUDGE_STORAGE_KEY)).toBe("2026-12-03|ended");
    second.unmount();
    act(() => useUIStore.setState({ toasts: [] }));

    renderNudge();
    expect(useUIStore.getState().toasts).toHaveLength(0);
  });

  it("does not let an earlier ended reminder block anything the next day", () => {
    localStorage.setItem(TRIAL_NUDGE_STORAGE_KEY, "2026-12-02|ended");
    vi.mocked(useTrialDaysRemaining).mockReturnValue(0);
    renderNudge();
    expect(useUIStore.getState().toasts).toHaveLength(1);
  });

  it("records the day only once the toast was added", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    const realAdd = useUIStore.getState().addToast;
    useUIStore.setState({ addToast: () => "" });
    render(<TrialNudgeToast />).unmount();
    expect(localStorage.getItem(TRIAL_NUDGE_STORAGE_KEY)).toBeNull();
    useUIStore.setState({ addToast: realAdd });
  });

  it("does not show twice when the effect reruns", () => {
    vi.mocked(useTrialDaysRemaining).mockReturnValue(4);
    const { rerender } = renderNudge();
    vi.mocked(useTrialDaysRemaining).mockReturnValue(3);
    rerender(
      <>
        <TrialNudgeToast />
        <ToastContainer />
      </>,
    );
    expect(useUIStore.getState().toasts).toHaveLength(1);
  });
});
