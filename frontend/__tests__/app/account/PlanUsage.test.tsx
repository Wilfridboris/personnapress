import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const usage = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ fetchAPI: (path: string) => (path === "/clipping/usage" ? usage() : Promise.reject(new Error(path))) }));

import { PlanUsage, allowanceText, formatPlanDate, planDateLine } from "@/app/(app)/account/PlanUsage";
import type { SubscriptionInfo } from "@/lib/types";

const PLAN: SubscriptionInfo = {
  plan_tier: "growth",
  status: "active",
  campaigns_used: 7,
  clients_count: 2,
  image_gen_used: 0,
  roadmaps_used: 1,
  billing_cycle_start: "2026-12-01T00:00:00",
  billing_cycle_end: "2027-02-03T00:00:00",
  plan_limits: { campaigns: 10, clients: 5, image_gens: 30, roadmaps: 4 },
} as SubscriptionInfo;

function clipping(usedSeconds: number, reservedSeconds: number, limitSeconds: number | null) {
  return {
    transcription: { limit_seconds: limitSeconds, used_seconds: usedSeconds, reserved_seconds: reservedSeconds },
    suggestions: { limit_runs: 10, used_runs: 3 },
  };
}

function renderUsage(sub: SubscriptionInfo = PLAN) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <PlanUsage subscription={sub} />
    </QueryClientProvider>,
  );
}

function value(label: string) {
  return screen.getByText(label, { selector: "dt" }).nextElementSibling?.textContent;
}

beforeEach(() => {
  usage.mockReset();
});

describe("planDateLine", () => {
  it.each([
    ["trialing", "Trial ends 3 Feb 2027"],
    ["active", "Renews 3 Feb 2027"],
    ["past_due", "Payment due since 3 Feb 2027"],
    ["unpaid", "Payment due since 3 Feb 2027"],
    ["canceled", null],
    ["trial_expired", null],
    ["incomplete", null],
    ["paused", null],
  ])("for %s is %s", (status, expected) => {
    expect(planDateLine({ status, billing_cycle_end: "2027-02-03T00:00:00" })).toBe(expected);
  });

  it("reads a naive server date as UTC, so late evening does not slip a day", () => {
    expect(formatPlanDate("2027-02-03T23:30:00")).toBe("3 Feb 2027");
    expect(formatPlanDate("2027-02-03T00:00:00Z")).toBe("3 Feb 2027");
  });

  it.each([[""], ["not a date"], [null], [undefined]])("has no line for %s", (end) => {
    expect(planDateLine({ status: "active", billing_cycle_end: end as string })).toBeNull();
  });
});

describe("allowanceText", () => {
  it("says used of limit, or Unlimited", () => {
    expect(allowanceText(7, 10)).toBe("7 of 10");
    expect(allowanceText(0, 4)).toBe("0 of 4");
    expect(allowanceText(3, 999_999)).toBe("Unlimited");
    expect(allowanceText(3, null)).toBe("Unlimited");
  });
});

describe("PlanUsage", () => {
  it("rounds transcription minutes down, counting time held by running work", async () => {
    // 59 s used + 60 s reserved = 1 minute 59 s, shown as 1; 3599 s limit is 59 minutes.
    usage.mockResolvedValue(clipping(59, 60, 3599));
    renderUsage();
    await waitFor(() => expect(value("Clipping transcription minutes")).toBe("1 of 59"));
    expect(value("Clip suggestion runs")).toBe("3 of 10");
  });

  it("says Loading while the clipping usage is on its way", () => {
    usage.mockReturnValue(new Promise(() => {}));
    renderUsage();
    expect(value("Clipping transcription minutes")).toBe("Loading");
    expect(value("Campaigns")).toBe("7 of 10");
  });

  it("says Not available right now when clipping usage fails", async () => {
    usage.mockRejectedValue(new Error("boom"));
    renderUsage();
    await waitFor(() => expect(value("Clip suggestion runs")).toBe("Not available right now."));
    expect(value("Clipping transcription minutes")).toBe("Not available right now.");
  });

  it("shows the plan name, badge and date line", async () => {
    usage.mockResolvedValue(clipping(0, 0, null));
    renderUsage({ ...PLAN, status: "past_due" } as SubscriptionInfo);
    expect(screen.getByText("Growth")).toBeInTheDocument();
    expect(screen.getByText("Payment due")).toBeInTheDocument();
    expect(screen.getByText("Payment due since 3 Feb 2027")).toBeInTheDocument();
    await waitFor(() => expect(value("Clipping transcription minutes")).toBe("Unlimited"));
  });
});
