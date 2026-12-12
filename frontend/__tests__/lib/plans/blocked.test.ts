import { describe, it, expect } from "vitest";
import { APIError } from "@/lib/api";
import {
  allowanceUsageLine,
  planBlockedAction,
  isPlanBlockedError,
  isPlanBlockedStatus,
  planBlockedReason,
  planBlockedStatusFromError,
} from "@/lib/plans/blocked";

const BANNED = /[—–!]|--/;

describe("planBlockedReason (s37)", () => {
  it.each([
    ["trial_expired", "Your trial has ended.", "Your trial has ended. To keep creating and publishing, choose a plan."],
    [
      "past_due",
      "Payment due.",
      "Your last payment did not go through. Update your payment details to keep creating and publishing.",
    ],
    [
      "unpaid",
      "Payment due.",
      "Your last payment did not go through. Update your payment details to keep creating and publishing.",
    ],
    ["canceled", "Your plan is canceled.", "Your plan is canceled. To keep creating and publishing, choose a plan."],
    ["incomplete_expired", "Your plan is canceled.", "Your plan is canceled. To keep creating and publishing, choose a plan."],
    ["paused", "Your plan is canceled.", "Your plan is canceled. To keep creating and publishing, choose a plan."],
  ])("gives %s its short and banner sentences", (status, short, long) => {
    expect(isPlanBlockedStatus(status)).toBe(true);
    expect(planBlockedReason(status)).toBe(short);
    expect(planBlockedReason(status, "long")).toBe(long);
    expect(`${short} ${long}`).not.toMatch(BANNED);
    // The retired button label never starts a sentence.
    expect(long).not.toMatch(/(^|\. )Choose a plan/);
  });

  it.each([["active"], ["trialing"], [""], [null], [undefined]])("does not block %s", (status) => {
    expect(isPlanBlockedStatus(status)).toBe(false);
    expect(planBlockedReason(status)).toBeNull();
    expect(planBlockedReason(status, "long")).toBeNull();
  });
});

describe("planBlockedAction", () => {
  it.each([["past_due"], ["unpaid"]])("sends %s to Billing with Update payment", (status) => {
    expect(planBlockedAction(status)).toEqual({ label: "Update payment", href: "/account#billing" });
  });

  it.each([["trial_expired"], ["canceled"], ["incomplete_expired"], ["paused"]])("sends %s to See plans", (status) => {
    expect(planBlockedAction(status)).toEqual({ label: "See plans", href: "/account#choose-plan" });
  });
});

describe("isPlanBlockedError and planBlockedStatusFromError", () => {
  it.each([
    ["TRIAL_EXPIRED", "trial_expired"],
    ["PAYMENT_DUE", "past_due"],
    ["PLAN_CANCELED", "canceled"],
  ])("accepts %s", (code, status) => {
    const err = new APIError("Refused.", code, 403);
    expect(isPlanBlockedError(err)).toBe(true);
    expect(planBlockedStatusFromError(err)).toBe(status);
  });

  it("prefers the status the server sent", () => {
    const err = new APIError("Refused.", "PAYMENT_DUE", 403, { status: "unpaid" });
    expect(planBlockedStatusFromError(err)).toBe("unpaid");
    const odd = new APIError("Refused.", "PAYMENT_DUE", 403, { status: "active" });
    expect(planBlockedStatusFromError(odd)).toBe("past_due");
  });

  it("rejects other errors", () => {
    expect(isPlanBlockedError(new APIError("Limit.", "CAMPAIGN_LIMIT_EXCEEDED", 403))).toBe(false);
    expect(isPlanBlockedError(new Error("TRIAL_EXPIRED"))).toBe(false);
    expect(isPlanBlockedError({ code: "TRIAL_EXPIRED" })).toBe(false);
    expect(planBlockedStatusFromError(new Error("x"))).toBeNull();
  });
});

describe("allowanceUsageLine", () => {
  it("names the used count and the limit", () => {
    expect(allowanceUsageLine(7, 10, "Campaigns")).toBe("7 of 10 Campaigns used this month.");
    expect(allowanceUsageLine(1, 4, "week plans")).toBe("1 of 4 week plans used this month.");
    expect(allowanceUsageLine(2, 5, "Clients", "")).toBe("2 of 5 Clients used.");
  });

  it("says nothing for Unlimited or an unknown limit", () => {
    expect(allowanceUsageLine(3, 999_999, "Campaigns")).toBeNull();
    expect(allowanceUsageLine(3, null, "Campaigns")).toBeNull();
    expect(allowanceUsageLine(undefined, 10, "Campaigns")).toBeNull();
  });
});
