import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { VerifyEmailClient } from "@/app/(auth)/verify-email/VerifyEmailClient";

const SENT = "If that address is registered and unverified, a new email is on its way.";
const RATE_LIMITED = "Too many requests. Wait a minute, then try again.";
const FAILED = "We could not send the email. Try again.";
const COOLDOWN = "Please wait a moment before requesting another email.";

const fetchMock = vi.fn();

function response(status: number, body: unknown = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function clickResend() {
  fireEvent.click(screen.getByRole("button", { name: "Resend verification email" }));
}

describe("VerifyEmailClient", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("posts the email and shows the non-committal sent message on 200", async () => {
    fetchMock.mockResolvedValue(response(200, { message: "ok" }));
    render(<VerifyEmailClient email="a@example.com" />);
    clickResend();

    expect(await screen.findByRole("status")).toHaveTextContent(SENT);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/api\/v1\/auth\/resend-verification$/);
    expect(init).toMatchObject({ method: "POST", body: JSON.stringify({ email: "a@example.com" }) });
  });

  it("starts the cooldown after a successful send, without disabling the button", async () => {
    fetchMock.mockResolvedValue(response(200));
    render(<VerifyEmailClient email="a@example.com" />);
    clickResend();
    await screen.findByText(SENT);

    clickResend();
    expect(await screen.findByText(COOLDOWN)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Resend verification email" })).toBeEnabled();

    // A further click inside the window still shows the message and sends nothing.
    clickResend();
    expect(screen.getByText(COOLDOWN)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends again once the cooldown window has passed", async () => {
    const now = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    fetchMock.mockResolvedValue(response(200));
    render(<VerifyEmailClient email="a@example.com" />);
    clickResend();
    await screen.findByText(SENT);

    clickResend();
    expect(await screen.findByText(COOLDOWN)).toBeInTheDocument();

    now.mockReturnValue(1_000_000 + 60_001);
    clickResend();
    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    now.mockRestore();
  });

  it("disables the button while sending and sends once for two quick clicks", async () => {
    fetchMock.mockReturnValue(new Promise(() => {}));
    render(<VerifyEmailClient email="a@example.com" />);
    const button = screen.getByRole("button", { name: "Resend verification email" });
    fireEvent.click(button);
    fireEvent.click(button);

    expect(button).toBeDisabled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends once when the form is submitted twice while sending", () => {
    fetchMock.mockReturnValue(new Promise(() => {}));
    render(<VerifyEmailClient />);
    const input = screen.getByLabelText("Email address");
    fireEvent.change(input, { target: { value: "b@example.com" } });
    fireEvent.submit(input.closest("form")!);
    fireEvent.submit(input.closest("form")!);

    expect(screen.getByRole("button", { name: "Resend verification email" })).toBeDisabled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends nothing for a whitespace-only address", () => {
    render(<VerifyEmailClient email="   " />);
    clickResend();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("sends nothing when the typed address is only whitespace", () => {
    render(<VerifyEmailClient />);
    const input = screen.getByLabelText("Email address");
    fireEvent.change(input, { target: { value: "   " } });
    expect(screen.getByRole("button", { name: "Resend verification email" })).toBeDisabled();
    fireEvent.submit(input.closest("form")!);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("trims the address before sending", async () => {
    fetchMock.mockResolvedValue(response(200));
    render(<VerifyEmailClient />);
    fireEvent.change(screen.getByLabelText("Email address"), { target: { value: "  b@example.com " } });
    clickResend();

    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ body: JSON.stringify({ email: "b@example.com" }) });
  });

  it("says too many requests on 429 and records no cooldown", async () => {
    fetchMock.mockResolvedValueOnce(
      response(429, { error: { code: "RATE_LIMIT_EXCEEDED" } }),
    );
    render(<VerifyEmailClient email="a@example.com" />);
    clickResend();

    expect(await screen.findByRole("alert")).toHaveTextContent(RATE_LIMITED);
    expect(screen.queryByText(SENT)).not.toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(response(200));
    clickResend();
    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("says the email could not be sent on another error status, with no cooldown", async () => {
    fetchMock.mockResolvedValueOnce(response(500));
    render(<VerifyEmailClient email="a@example.com" />);
    clickResend();

    expect(await screen.findByRole("alert")).toHaveTextContent(FAILED);
    expect(screen.queryByText(SENT)).not.toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(response(200));
    clickResend();
    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("says the email could not be sent on a network error", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<VerifyEmailClient email="a@example.com" />);
    clickResend();

    expect(await screen.findByRole("alert")).toHaveTextContent(FAILED);
    expect(screen.queryByText(SENT)).not.toBeInTheDocument();
  });

  it("sends the typed address when no email was passed in", async () => {
    fetchMock.mockResolvedValue(response(200));
    render(<VerifyEmailClient />);
    fireEvent.change(screen.getByLabelText("Email address"), { target: { value: "b@example.com" } });
    clickResend();

    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ body: JSON.stringify({ email: "b@example.com" }) });
  });
});
