/**
 * Batch 15 (s43): WCAG 2.2 AA axe check of Account: Profile (password and
 * Google-only), Plan and usage with the real plan picker, Billing, the load
 * error, the delete account dialog, and the Help page.
 */
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useUIStore } from "@/lib/stores/useUIStore";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

const api = vi.hoisted(() => ({
  getPlan: vi.fn(),
  getMe: vi.fn(),
  clippingUsage: vi.fn(),
}));

vi.mock("@/lib/api", () => {
  class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code: string, status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  }
  return {
    APIError,
    fetchAPI: (path: string) => (path === "/clipping/usage" ? api.clippingUsage() : Promise.resolve({})),
    subscriptionsApi: { getMe: api.getPlan, createCheckout: vi.fn(), createPortal: vi.fn() },
    accountApi: {
      getMe: api.getMe,
      deleteAccount: vi.fn(),
      changePassword: vi.fn(),
      exportData: vi.fn(),
    },
  };
});
vi.mock("@/lib/auth", () => ({ logout: vi.fn() }));

import { AccountClient } from "@/app/(app)/account/AccountClient";
import SupportPage from "@/app/(app)/account/support/page";


const PLAN = {
  plan_tier: "growth",
  status: "active",
  campaigns_used: 3,
  clients_count: 1,
  image_gen_used: 2,
  roadmaps_used: 0,
  billing_cycle_start: "2026-12-01T00:00:00",
  billing_cycle_end: "2026-12-31T00:00:00",
  plan_limits: { campaigns: 30, clients: 5, image_gens: 30, roadmaps: 4 },
};

const CLIPPING = {
  plan: "growth",
  plan_label: "Growth",
  month: "2026-12-01",
  resets_on: "2027-01-01",
  max_recording_seconds: 7200,
  near_limit_share: 0.8,
  transcription: { limit_seconds: 18000, used_seconds: 1500, reserved_seconds: 300, remaining_seconds: 16200 },
  suggestions: { limit_runs: 20, used_runs: 4, remaining_runs: 16 },
  clients: [],
  upgrade_url: "/account#choose-plan",
};

function renderAccount() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <main>
        <AccountClient createObjectUrl={() => "blob:x"} revokeObjectUrl={() => {}} />
      </main>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getPlan.mockResolvedValue(PLAN);
  api.getMe.mockResolvedValue({ email: "owner@example.com", has_password: true });
  api.clippingUsage.mockResolvedValue(CLIPPING);
  useUIStore.setState({ toasts: [] });
});

describe("Account a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("Profile, Plan and usage, and Billing, with a password", async () => {
    const { container } = renderAccount();
    await screen.findByText("Growth");
    await screen.findByLabelText("Current password");
    await expectNoSeriousViolations(container);
  });

  it("a Google-only account", async () => {
    api.getMe.mockResolvedValue({ email: "owner@example.com", has_password: false });
    const { container } = renderAccount();
    await screen.findByText(/You sign in with Google\./);
    await expectNoSeriousViolations(container);
  });

  it("a trial that has ended", async () => {
    api.getPlan.mockResolvedValue({ ...PLAN, status: "trial_expired", plan_tier: "starter" });
    const { container } = renderAccount();
    await waitFor(() => expect(api.getPlan).toHaveBeenCalled());
    await screen.findByRole("region", { name: "Choose your plan" });
    await expectNoSeriousViolations(container);
  });

  it("the account fails to load", async () => {
    api.getMe.mockRejectedValue(new Error("boom"));
    api.getPlan.mockRejectedValue(new Error("boom"));
    const { container } = renderAccount();
    await screen.findByText("We could not load your account.");
    await expectNoSeriousViolations(container);
  });

  it("the password form shows its errors", async () => {
    const { container } = renderAccount();
    await screen.findByLabelText("Current password");
    const form = screen.getByLabelText("Current password").closest("form")!;
    fireEvent.submit(form);
    await waitFor(() => expect(container.querySelector("[aria-invalid='true']")).not.toBeNull());
    await expectNoSeriousViolations(container);
  });

  it("the delete account dialog", async () => {
    renderAccount();
    const trigger = await screen.findByRole("button", { name: "Delete account" });
    await waitFor(() => expect(trigger).toBeEnabled());
    fireEvent.click(trigger);
    await screen.findByRole("dialog");
    await expectNoSeriousViolations(document.body);
  });
});

describe("Help page a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("has no serious violations", async () => {
    const { container } = render(
      <main>
        <SupportPage />
      </main>,
    );
    expect(screen.getByText("Opens a pre-filled email for common requests.")).toBeInTheDocument();
    const bug = screen.getByRole("link", { name: "Report a bug" });
    expect(decodeURIComponent(bug.getAttribute("href")!)).toBe("mailto:support@personnapress.com?subject=Bug report, PersonnaPress");
    for (const link of container.querySelectorAll("a[href*='subject=']")) {
      expect(decodeURIComponent(link.getAttribute("href")!)).not.toMatch(/ - |--/);
    }
    await expectNoSeriousViolations(container);
  });
});
