import { describe, it, expect } from "vitest";
import { metadata as forgotMetadata } from "@/app/(auth)/forgot-password/page";
import { metadata as resetMetadata } from "@/app/(auth)/reset-password/page";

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
