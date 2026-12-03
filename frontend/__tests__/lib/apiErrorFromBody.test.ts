import { describe, expect, it } from "vitest";
import { apiErrorFromBody } from "@/lib/api";
import { limitRefusal } from "@/lib/clipping/usageApi";

describe("apiErrorFromBody detail (Story 31.11)", () => {
  it("keeps the server's error.detail so a limit refusal can show its reset date and link", () => {
    const err = apiErrorFromBody(
      {
        detail: {
          error: {
            code: "TRANSCRIPTION_LIMIT",
            message: "Over.",
            detail: { plan: "starter", resets_on: "2027-01-01", upgrade_url: "/account#choose-plan" },
          },
        },
      },
      422,
    );
    expect(err.status).toBe(422);
    expect(err.detail).toEqual({ plan: "starter", resets_on: "2027-01-01", upgrade_url: "/account#choose-plan" });
    expect(limitRefusal(err)).toEqual({
      code: "TRANSCRIPTION_LIMIT",
      message: "Over.",
      resetsOn: "2027-01-01",
      plan: "starter",
      upgradeHref: "/account#choose-plan",
    });
  });

  it("leaves detail undefined when it is missing or not an object", () => {
    expect(apiErrorFromBody({ detail: { error: { code: "X", message: "m" } } }, 400).detail).toBeUndefined();
    expect(apiErrorFromBody({ detail: { error: { code: "X", message: "m", detail: [1] } } }, 400).detail).toBeUndefined();
    expect(apiErrorFromBody({ detail: "plain" }, 400).detail).toBeUndefined();
  });

  it("exposes a FastAPI validation list as detail.errors", () => {
    const issues = [{ loc: ["body", "password"], type: "string_too_short", msg: "short" }];
    const err = apiErrorFromBody({ detail: issues }, 422);
    expect(err.status).toBe(422);
    expect(err.code).toBe("UNKNOWN_ERROR");
    expect(err.detail).toEqual({ errors: issues });
  });

  it("offers no upgrade link when the plan could not be read", () => {
    const err = apiErrorFromBody(
      { detail: { error: { code: "SUGGESTION_LIMIT", message: "Try again.", detail: { plan: "unverified", resets_on: null } } } },
      422,
    );
    expect(limitRefusal(err)).toMatchObject({ upgradeHref: null, resetsOn: null });
  });
});
