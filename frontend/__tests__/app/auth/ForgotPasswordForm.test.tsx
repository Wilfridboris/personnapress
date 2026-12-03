import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { ForgotPasswordForm, RESEND_COOLDOWN_SECONDS } from "@/app/(auth)/forgot-password/ForgotPasswordForm";

const mockFetchAPI = vi.fn();

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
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
    fetchAPI: (...args: unknown[]) => mockFetchAPI(...args),
    APIError,
  };
});

import { APIError } from "@/lib/api";

/** Let React run pending effects (the countdown timer is set in one). */
async function flushEffects() {
  await act(async () => {});
}

async function waitOutCooldown() {
  await flushEffects();
  for (let i = 0; i < RESEND_COOLDOWN_SECONDS; i++) {
    await act(async () => {
      vi.advanceTimersByTime(1000);
    });
  }
}

function submitEmail(value: string) {
  fireEvent.change(screen.getByLabelText("Email address"), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Send reset link" }));
}

describe("ForgotPasswordForm", () => {
  beforeEach(() => {
    mockFetchAPI.mockReset();
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders the request form", () => {
    render(<ForgotPasswordForm />);
    expect(screen.getByRole("heading", { name: "Reset your password" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Back to log in/ })).toHaveAttribute("href", "/login");
  });

  it("blocks an empty email without calling the API", () => {
    render(<ForgotPasswordForm />);
    fireEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(screen.getByText("Enter your email address.")).toBeInTheDocument();
    expect(mockFetchAPI).not.toHaveBeenCalled();
  });

  it("blocks an invalid email without calling the API", () => {
    render(<ForgotPasswordForm />);
    submitEmail("not-an-email");
    expect(screen.getByText("Enter a valid email address.")).toBeInTheDocument();
    expect(mockFetchAPI).not.toHaveBeenCalled();
  });

  it("posts the email and shows the inbox state", async () => {
    mockFetchAPI.mockResolvedValue({ message: "ok" });
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");

    await screen.findByRole("heading", { name: "Check your inbox" });
    expect(mockFetchAPI).toHaveBeenCalledWith("/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ email: "me@example.com" }),
    });
    expect(screen.getByRole("status")).toHaveTextContent(
      "If an account uses me@example.com, a reset link is on its way. It expires in 60 minutes.",
    );
  });

  it("sends again after the cooldown and confirms", async () => {
    mockFetchAPI.mockResolvedValue({ message: "ok" });
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByRole("heading", { name: "Check your inbox" });
    await waitOutCooldown();

    fireEvent.click(screen.getByRole("button", { name: "Send again" }));
    await screen.findByText("Sent again.");
    expect(mockFetchAPI).toHaveBeenCalledTimes(2);
    expect(mockFetchAPI.mock.calls[1][1]).toEqual({
      method: "POST",
      body: JSON.stringify({ email: "me@example.com" }),
    });
  });

  it("returns to an empty form for a different email", async () => {
    mockFetchAPI.mockResolvedValue({ message: "ok" });
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByRole("heading", { name: "Check your inbox" });

    fireEvent.click(screen.getByRole("button", { name: "Use a different email" }));
    expect(screen.getByLabelText("Email address")).toHaveValue("");
  });

  it("shows the rate limit copy", async () => {
    mockFetchAPI.mockRejectedValue(new APIError("Too many requests", "RATE_LIMIT_EXCEEDED", 429));
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByText("Too many attempts. Wait a minute and try again.");
    expect(screen.queryByRole("heading", { name: "Check your inbox" })).not.toBeInTheDocument();
  });

  it("shows the generic failure copy", async () => {
    mockFetchAPI.mockRejectedValue(new Error("boom"));
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByText("We could not send the link. Try again.");
  });

  it("shows sending while busy", async () => {
    let resolve: (v: unknown) => void = () => {};
    mockFetchAPI.mockReturnValue(new Promise((r) => (resolve = r)));
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    expect(screen.getByRole("button", { name: "Sending..." })).toBeDisabled();
    resolve({ message: "ok" });
    await waitFor(() => expect(screen.getByRole("heading", { name: "Check your inbox" })).toBeInTheDocument());
  });

  it("disables send again for 30 seconds with a countdown", async () => {
    mockFetchAPI.mockResolvedValue({ message: "ok" });
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByRole("heading", { name: "Check your inbox" });

    expect(screen.getByRole("button", { name: "Send again in 30s" })).toBeDisabled();
    await flushEffects();
    await act(async () => {
      vi.advanceTimersByTime(1000);
    });
    expect(screen.getByRole("button", { name: "Send again in 29s" })).toBeDisabled();
    await waitOutCooldown();
    expect(screen.getByRole("button", { name: "Send again" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Send again" }));
    await screen.findByText("Sent again.");
    expect(screen.getByRole("button", { name: "Send again in 30s" })).toBeDisabled();
  });

  it("shows the failure copy when sending again fails", async () => {
    mockFetchAPI.mockResolvedValueOnce({ message: "ok" }).mockRejectedValueOnce(new Error("boom"));
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByRole("heading", { name: "Check your inbox" });
    await waitOutCooldown();

    fireEvent.click(screen.getByRole("button", { name: "Send again" }));
    await screen.findByText("We could not send the link. Try again.");
    expect(screen.queryByText("Sent again.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send again" })).toBeEnabled();
  });

  it("shows the rate limit copy when sending again is refused", async () => {
    mockFetchAPI
      .mockResolvedValueOnce({ message: "ok" })
      .mockRejectedValueOnce(new APIError("Too many requests", "RATE_LIMIT_EXCEEDED", 429));
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByRole("heading", { name: "Check your inbox" });
    await waitOutCooldown();

    fireEvent.click(screen.getByRole("button", { name: "Send again" }));
    await screen.findByText("Too many attempts. Wait a minute and try again.");
  });

  it("puts a server 422 on the email field", async () => {
    mockFetchAPI.mockRejectedValue(new APIError("Something went wrong.", "UNKNOWN_ERROR", 422));
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    await screen.findByText("Enter a valid email address.");
    expect(screen.queryByText("We could not send the link. Try again.")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Email address")).toHaveAttribute("aria-invalid", "true");
  });

  it("moves focus to the inbox heading and back to the field", async () => {
    mockFetchAPI.mockResolvedValue({ message: "ok" });
    render(<ForgotPasswordForm />);
    submitEmail("me@example.com");
    const heading = await screen.findByRole("heading", { name: "Check your inbox" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(screen.getByRole("status")).not.toContainElement(heading);

    fireEvent.click(screen.getByRole("button", { name: "Use a different email" }));
    await waitFor(() => expect(screen.getByLabelText("Email address")).toHaveFocus());
  });
});
