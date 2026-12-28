import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { VerifyEmailClient } from "@/app/(auth)/verify-email/VerifyEmailClient";
import { SIGNUP_EMAIL_KEY } from "@/lib/signupEmail";

const SENT = "Sent. It can take a minute to arrive.";
const RATE_LIMITED = "Too many requests. Try again in a minute.";
const FAILED = "The email was not sent. Try again.";

const fetchMock = vi.fn();

function response(status: number, body: unknown = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function resendButton() {
  return screen.getByRole("button", { name: /^(Resend email|Resend in \d+s)$/ });
}

async function clickResend() {
  await act(async () => {
    fireEvent.click(resendButton());
  });
}

describe("VerifyEmailClient (s34)", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    window.sessionStorage.clear();
  });

  it("shows the heading, the address from the link and the resend button", () => {
    render(<VerifyEmailClient email="a@example.com" />);
    expect(screen.getByRole("heading", { level: 1, name: "Check your inbox" })).toBeInTheDocument();
    expect(screen.getByText(/We sent a link to/)).toHaveTextContent(
      "We sent a link to a@example.com. Open it to finish signing up."
    );
    expect(screen.getByRole("button", { name: "Resend email" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Wrong email?" })).toHaveAttribute("href", "/register");
  });

  it("reads the address from sessionStorage when the link has none", () => {
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "s@example.com");
    render(<VerifyEmailClient />);
    expect(screen.getByText(/We sent a link to/)).toHaveTextContent("s@example.com");
  });

  it("posts the address and says it was sent", async () => {
    fetchMock.mockResolvedValue(response(200, { message: "ok" }));
    render(<VerifyEmailClient email="a@example.com" />);
    await clickResend();

    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/api\/v1\/auth\/resend-verification$/);
    expect(init).toMatchObject({ method: "POST", body: JSON.stringify({ email: "a@example.com" }) });
  });

  it("counts down for 60 seconds after a send, announces it once, then allows another", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    fetchMock.mockResolvedValue(response(200));
    render(<VerifyEmailClient email="a@example.com" />);
    await clickResend();

    expect(screen.getByRole("button", { name: "Resend in 60s" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("You can send another email in 60 seconds.")).toBeInTheDocument();

    await act(async () => {
      vi.advanceTimersByTime(18_000);
    });
    expect(screen.getByRole("button", { name: "Resend in 42s" })).toBeInTheDocument();

    // A click inside the window sends nothing.
    await clickResend();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(43_000);
    });
    expect(screen.getByRole("button", { name: "Resend email" })).not.toHaveAttribute("aria-disabled");
    await clickResend();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("shows the button loading while sending and sends once for two quick clicks", async () => {
    fetchMock.mockReturnValue(new Promise(() => {}));
    render(<VerifyEmailClient email="a@example.com" />);
    const button = screen.getByRole("button", { name: "Resend email" });
    fireEvent.click(button);
    fireEvent.click(button);

    expect(button).toHaveAttribute("aria-busy", "true");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("says too many requests on 429 and starts the cooldown", async () => {
    fetchMock.mockResolvedValueOnce(response(429, { error: { code: "RATE_LIMIT_EXCEEDED" } }));
    render(<VerifyEmailClient email="a@example.com" />);
    await clickResend();

    expect(await screen.findByRole("alert")).toHaveTextContent(RATE_LIMITED);
    expect(screen.queryByText(SENT)).not.toBeInTheDocument();
    expect(resendButton()).toHaveAccessibleName(/Resend in \d+s/);
  });

  it("says the email was not sent on another error, and the button works again", async () => {
    fetchMock.mockResolvedValueOnce(response(500));
    render(<VerifyEmailClient email="a@example.com" />);
    await clickResend();

    expect(await screen.findByRole("alert")).toHaveTextContent(FAILED);
    expect(screen.getByRole("button", { name: "Resend email" })).not.toHaveAttribute("aria-disabled");

    fetchMock.mockResolvedValueOnce(response(200));
    await clickResend();
    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("says the email was not sent on a network error", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<VerifyEmailClient email="a@example.com" />);
    await clickResend();

    expect(await screen.findByRole("alert")).toHaveTextContent(FAILED);
  });

  it("without an address asks for it, and then claims no more than the server said", async () => {
    fetchMock.mockResolvedValue(response(200));
    render(<VerifyEmailClient />);
    expect(screen.getByRole("heading", { level: 1, name: "Get a new link" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Log in." })).toHaveAttribute("href", "/login");
    const input = screen.getByLabelText("Email");
    fireEvent.change(input, { target: { value: "  b@example.com " } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send the link" }));
    });

    expect(fetchMock.mock.calls[0][1]).toMatchObject({ body: JSON.stringify({ email: "b@example.com" }) });
    expect(await screen.findByRole("heading", { level: 1, name: "Check your inbox" })).toHaveFocus();
    expect(screen.getByText(/still needs confirming/)).toHaveTextContent(
      "If b@example.com still needs confirming, a new link is on its way. It works for 24 hours."
    );
    expect(screen.queryByText(/We sent a link to|^Sent\./)).toBeNull();
    // Not kept: a reload would say that a link was sent to it.
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Use another email" }));
    expect(screen.getByRole("heading", { level: 1, name: "Get a new link" })).toHaveFocus();
    expect(screen.getByLabelText("Email")).toHaveValue("  b@example.com ".trim());
  });

  it("from a link that no longer works starts with the known address and claims nothing", async () => {
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "s@example.com");
    fetchMock.mockResolvedValue(response(200));
    render(<VerifyEmailClient askFirst />);
    expect(screen.getByRole("heading", { level: 1, name: "Get a new link" })).toBeInTheDocument();
    expect(screen.queryByText(/We sent a link to/)).toBeNull();
    expect(screen.getByLabelText("Email")).toHaveValue("s@example.com");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send the link" }));
    });
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ body: JSON.stringify({ email: "s@example.com" }) });
    expect(screen.getByText(/still needs confirming/)).toHaveTextContent("s@example.com");
  });

  it("without an address sends nothing for an empty field and says why", async () => {
    render(<VerifyEmailClient />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "   " } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send the link" }));
    });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Email")).toHaveAccessibleDescription(/Enter the email you signed up with\./);
  });

  it("Wrong email? keeps the address for the sign-up form", () => {
    render(<VerifyEmailClient email="a@example.com" />);
    fireEvent.click(screen.getByRole("link", { name: "Wrong email?" }));
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBe("a@example.com");
  });

  it("never puts the address in a URL", () => {
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "s@example.com");
    render(<VerifyEmailClient />);
    for (const link of screen.getAllByRole("link")) {
      expect(link.getAttribute("href")).not.toContain("example.com");
    }
  });

  it("falls back to sessionStorage when ?email= is empty", () => {
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "s@example.com");
    render(<VerifyEmailClient email="" />);
    expect(screen.getByText(/We sent a link to/)).toHaveTextContent("s@example.com");
  });

  it("announces the wait when the typed-email form is sent again during the cooldown", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    fetchMock.mockResolvedValue(response(429));
    render(<VerifyEmailClient />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "b@example.com" } });
    const form = screen.getByLabelText("Email").closest("form")!;
    await act(async () => {
      fireEvent.submit(form);
    });
    expect(screen.getByRole("alert")).toHaveTextContent(RATE_LIMITED);

    await act(async () => {
      vi.advanceTimersByTime(18_000);
    });
    await act(async () => {
      fireEvent.submit(form);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText("You can send another email in 42 seconds.")).toBeInTheDocument();
  });
});
