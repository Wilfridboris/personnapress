import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams("token=abc"),
}));

import { VerifyEmailConfirmClient } from "@/app/(auth)/verify-email/confirm/VerifyEmailConfirmClient";
import { SIGNUP_EMAIL_KEY } from "@/lib/signupEmail";

const fetchMock = vi.fn();

function response(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("VerifyEmailConfirmClient sign-up address (s34)", () => {
  beforeEach(() => {
    replace.mockReset();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "new@example.com");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
  });

  it("forgets the address once the email is verified", async () => {
    fetchMock.mockResolvedValue(response(200, { redirect_url: "/onboarding" }));
    render(<VerifyEmailConfirmClient />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/onboarding"));
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBeNull();
  });

  it("keeps the address when verification fails", async () => {
    fetchMock.mockResolvedValue(response(400, { detail: { error: { message: "Expired." } } }));
    render(<VerifyEmailConfirmClient />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Expired.");
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBe("new@example.com");
  });
});
