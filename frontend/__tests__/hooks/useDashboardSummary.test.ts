/** The Dashboard summary query: no retry on 404, one retry otherwise, refetch every minute and on focus. */
import { describe, it, expect } from "vitest";
import { APIError } from "@/lib/api";
import { dashboardSummaryOptions } from "@/hooks/useDashboardSummary";

describe("dashboardSummaryOptions", () => {
  it("keys under the client's campaigns and runs only with a Client", () => {
    expect(dashboardSummaryOptions("c1").queryKey).toEqual(["campaigns", "c1", "dashboard"]);
    expect(dashboardSummaryOptions("c1").enabled).toBe(true);
    expect(dashboardSummaryOptions(null).enabled).toBe(false);
  });

  it("refetches every minute and on window focus", () => {
    const options = dashboardSummaryOptions("c1");
    expect(options.refetchInterval).toBe(60_000);
    expect(options.refetchOnWindowFocus).toBe(true);
    expect(options.staleTime).toBe(30_000);
  });

  it("does not retry a 404 and retries other errors once", () => {
    const { retry } = dashboardSummaryOptions("c1");
    expect(retry(0, new APIError("Not found", "NOT_FOUND", 404))).toBe(false);
    expect(retry(0, new APIError("Server error", "INTERNAL", 500))).toBe(true);
    expect(retry(1, new APIError("Server error", "INTERNAL", 500))).toBe(false);
    expect(retry(0, new Error("network"))).toBe(true);
    expect(retry(1, new Error("network"))).toBe(false);
  });
});
