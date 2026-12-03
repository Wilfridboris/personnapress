import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { ResetPasswordClient } from "@/app/(auth)/reset-password/ResetPasswordClient";

const mockFetchAPI = vi.fn();
const mockReplace = vi.fn();
const mockRefresh = vi.fn();
let mockSearch = "token=abc.def.ghi";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace, refresh: mockRefresh, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(mockSearch),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));

vi.mock("@/lib/api", () => {
  class APIError extends Error {
    code: string;
    status: number;
    detail?: Record<string, unknown>;
    constructor(message: string, code: string, status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  }
  return {
    fetchAPI: (...args: unknown[]) => mockFetchAPI(...args),
    APIError,
  };
});

import { APIError } from "@/lib/api";

function fill(password: string, confirm: string) {
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: confirm } });
  fireEvent.click(screen.getByRole("button", { name: "Save new password" }));
}

describe("ResetPasswordClient", () => {
  beforeEach(() => {
    mockFetchAPI.mockReset();
    mockReplace.mockReset();
    mockRefresh.mockReset();
    mockSearch = "token=abc.def.ghi";
  });

  it("renders the form with the hint", () => {
    render(<ResetPasswordClient />);
    expect(screen.getByRole("heading", { name: "Choose a new password" })).toBeInTheDocument();
    expect(screen.getByText("At least 8 characters")).toBeInTheDocument();
    expect(screen.getByLabelText("New password")).toHaveAttribute("autocomplete", "new-password");
  });

  it("blocks a short password without calling the API", () => {
    render(<ResetPasswordClient />);
    fill("short", "short");
    expect(screen.getByText("Use at least 8 characters.")).toBeInTheDocument();
    expect(mockFetchAPI).not.toHaveBeenCalled();
  });

  it("blocks mismatched passwords without calling the API", () => {
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-2");
    expect(screen.getByText("The passwords do not match.")).toBeInTheDocument();
    expect(mockFetchAPI).not.toHaveBeenCalled();
  });

  it("shows Saving and ignores a second click while the save is pending", async () => {
    mockFetchAPI.mockReturnValue(new Promise(() => {}));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    const submit = screen.getByRole("button", { name: "Saving" });
    await waitFor(() => expect(submit).toHaveAttribute("aria-busy", "true"));
    expect(submit).toHaveAttribute("aria-disabled", "true");
    const shown = within(submit).getByText("Saving");
    expect(shown).not.toHaveAttribute("aria-hidden");
    expect(within(submit).getByText("Save new password")).toHaveAttribute("aria-hidden", "true");
    fireEvent.click(submit);
    expect(mockFetchAPI).toHaveBeenCalledTimes(1);
  });

  it("shows the invalid link state when the token is missing", () => {
    mockSearch = "";
    render(<ResetPasswordClient />);
    expect(screen.getByRole("heading", { name: "This link no longer works" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Request a new link" })).toHaveAttribute("href", "/forgot-password");
  });

  it("posts token and password, then continues to the redirect", async () => {
    mockFetchAPI.mockResolvedValue({ redirect_url: "/onboarding" });
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");

    await screen.findByRole("heading", { name: "Your password is updated" });
    expect(mockFetchAPI).toHaveBeenCalledWith("/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ token: "abc.def.ghi", password: "long-enough-1" }),
    });
    expect(screen.getByText("You are signed in.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(mockRefresh).toHaveBeenCalled();
    expect(mockReplace).toHaveBeenCalledWith("/onboarding");
  });

  it("never follows an unexpected redirect", async () => {
    mockFetchAPI.mockResolvedValue({ redirect_url: "https://evil.example.com" });
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    await screen.findByRole("heading", { name: "Your password is updated" });

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(mockReplace).toHaveBeenCalledWith("/dashboard");
  });

  it.each([
    ["TOKEN_INVALID", "This reset link no longer works. Request a new one."],
    ["TOKEN_EXPIRED", "This reset link has expired. Request a new one."],
  ])("shows the invalid link state for %s", async (code, message) => {
    mockFetchAPI.mockRejectedValue(new APIError(message, code, 400));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");

    await screen.findByRole("heading", { name: "This link no longer works" });
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Request a new link" })).toHaveAttribute("href", "/forgot-password");
  });

  it("shows the rate limit copy", async () => {
    mockFetchAPI.mockRejectedValue(new APIError("Too many requests", "RATE_LIMIT_EXCEEDED", 429));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    await screen.findByText("Too many attempts. Wait a minute and try again.");
  });

  it("removes the token from the address bar but still sends it", async () => {
    render(<ResetPasswordClient />);
    expect(mockReplace).toHaveBeenCalledWith("/reset-password");

    mockSearch = "";
    mockFetchAPI.mockResolvedValue({ redirect_url: "/dashboard" });
    fill("long-enough-1", "long-enough-1");
    await screen.findByRole("heading", { name: "Your password is updated" });
    expect(JSON.parse(mockFetchAPI.mock.calls[0][1].body).token).toBe("abc.def.ghi");
  });

  it("does not rewrite the URL when there is no token", () => {
    mockSearch = "";
    render(<ResetPasswordClient />);
    expect(mockReplace).not.toHaveBeenCalled();
  });

  it("counts characters, not UTF-16 units, for the minimum", () => {
    render(<ResetPasswordClient />);
    // Seven emoji are 14 UTF-16 units but only 7 characters.
    const seven = String.fromCodePoint(0x1f600).repeat(7);
    fill(seven, seven);
    expect(screen.getByText("Use at least 8 characters.")).toBeInTheDocument();
    expect(mockFetchAPI).not.toHaveBeenCalled();
  });

  it("blocks more than 72 bytes without calling the API", () => {
    render(<ResetPasswordClient />);
    const long = String.fromCodePoint(0xe9).repeat(37); // 74 bytes, 37 characters
    fill(long, long);
    expect(screen.getByText("Use a shorter password.")).toBeInTheDocument();
    expect(mockFetchAPI).not.toHaveBeenCalled();
  });

  it("accepts exactly 72 bytes", async () => {
    mockFetchAPI.mockResolvedValue({ redirect_url: "/dashboard" });
    render(<ResetPasswordClient />);
    const exact = String.fromCodePoint(0xe9).repeat(36);
    fill(exact, exact);
    await screen.findByRole("heading", { name: "Your password is updated" });
  });

  it("shows the save failure copy for other errors", async () => {
    mockFetchAPI.mockRejectedValue(new APIError("boom", "INTERNAL_ERROR", 500));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    await screen.findByText("We could not save your password. Try again.");
    expect(screen.getByRole("heading", { name: "Choose a new password" })).toBeInTheDocument();
  });

  function validationError(loc: string[], type: string) {
    const err = new APIError("Something went wrong.", "UNKNOWN_ERROR", 422) as APIError & {
      detail?: Record<string, unknown>;
    };
    (err as { detail?: Record<string, unknown> }).detail = { errors: [{ loc, type, msg: "x" }] };
    return err;
  }

  it("maps a 422 on the token to the invalid link state", async () => {
    mockFetchAPI.mockRejectedValue(validationError(["body", "token"], "string_too_long"));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    await screen.findByRole("heading", { name: "This link no longer works" });
  });

  it("maps a 422 for a short password to the field", async () => {
    mockFetchAPI.mockRejectedValue(validationError(["body", "password"], "string_too_short"));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    await screen.findByText("Use at least 8 characters.");
  });

  it("maps a 422 for a long password to the field", async () => {
    mockFetchAPI.mockRejectedValue(validationError(["body", "password"], "value_error"));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    await screen.findByText("Use a shorter password.");
  });

  it("shows the save failure copy for a 422 without details", async () => {
    mockFetchAPI.mockRejectedValue(new APIError("Something went wrong.", "UNKNOWN_ERROR", 422));
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    await screen.findByText("We could not save your password. Try again.");
  });

  it("moves focus to the new heading and keeps status on the message only", async () => {
    mockFetchAPI.mockResolvedValue({ redirect_url: "/dashboard" });
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    const heading = await screen.findByRole("heading", { name: "Your password is updated" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(screen.getByRole("status")).toHaveTextContent("You are signed in.");
    expect(screen.getByRole("status")).not.toContainElement(heading);
  });

  it("moves focus to the invalid link heading", async () => {
    mockFetchAPI.mockRejectedValue(
      new APIError("This reset link no longer works. Request a new one.", "TOKEN_INVALID", 400),
    );
    render(<ResetPasswordClient />);
    fill("long-enough-1", "long-enough-1");
    const heading = await screen.findByRole("heading", { name: "This link no longer works" });
    await waitFor(() => expect(heading).toHaveFocus());
  });
});
