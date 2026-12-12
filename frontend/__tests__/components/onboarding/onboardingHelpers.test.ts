import { describe, it, expect } from "vitest";
import { APIError } from "@/lib/api";
import { defaultClientName, isPlanRefusal } from "@/components/onboarding/onboardingHelpers";

describe("defaultClientName", () => {
  it("uses the part before the at sign", () => {
    expect(defaultClientName("jane.doe@example.com")).toBe("jane.doe");
  });

  it("keeps at most 60 characters", () => {
    expect(defaultClientName(`${"a".repeat(80)}@example.com`)).toBe("a".repeat(60));
  });

  it("falls back to My brand", () => {
    expect(defaultClientName(null)).toBe("My brand");
    expect(defaultClientName("")).toBe("My brand");
    expect(defaultClientName("@example.com")).toBe("My brand");
    expect(defaultClientName("   @example.com")).toBe("My brand");
  });
});

describe("isPlanRefusal", () => {
  it.each(["CLIENT_LIMIT_REACHED", "TRIAL_EXPIRED", "PAYMENT_DUE", "PLAN_CANCELED"])("accepts %s", (code) => {
    expect(isPlanRefusal(new APIError("No", code, 403))).toBe(true);
  });

  it("rejects other errors", () => {
    expect(isPlanRefusal(new APIError("No", "VALIDATION_ERROR", 422))).toBe(false);
    expect(isPlanRefusal(new Error("No"))).toBe(false);
    expect(isPlanRefusal(null)).toBe(false);
  });
});
