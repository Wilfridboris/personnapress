import { describe, it, expect } from "vitest";
import { metadata as forgotMetadata } from "@/app/(auth)/forgot-password/page";
import { metadata as resetMetadata } from "@/app/(auth)/reset-password/page";
import { metadata as confirmMetadata } from "@/app/(auth)/verify-email/confirm/page";
import { generateMetadata as inboxMetadata } from "@/app/(auth)/verify-email/page";

describe("inbox page metadata", () => {
  it.each([
    [{}, "Check your inbox"],
    [{ new: "1" }, "Get a new link"],
  ])("for %o is titled %s", async (params, title) => {
    expect(await inboxMetadata({ searchParams: Promise.resolve(params) })).toEqual({ title });
  });
});

describe("password reset page metadata", () => {
  it("keeps the forgot password page out of search", () => {
    expect(forgotMetadata.title).toBe("Reset your password");
    expect(forgotMetadata.robots).toEqual({ index: false, follow: false });
  });

  it("keeps the reset page out of search and never sends a referrer", () => {
    expect(resetMetadata.title).toBe("Choose a new password");
    expect(resetMetadata.referrer).toBe("no-referrer");
    expect(resetMetadata.robots).toEqual({ index: false, follow: false });
  });
});

it("keeps the email confirmation page out of search and never sends a referrer", () => {
  expect(confirmMetadata.title).toBe("Confirm your email");
  expect(confirmMetadata.referrer).toBe("no-referrer");
  expect(confirmMetadata.robots).toEqual({ index: false, follow: false });
});
