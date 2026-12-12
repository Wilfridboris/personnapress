import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
}));

import { RegisterForm } from "@/app/(auth)/register/RegisterForm";
import { SIGNUP_EMAIL_KEY } from "@/lib/signupEmail";

const fetchMock = vi.fn();

function response(status: number, body: unknown = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function fill(email: string, password: string) {
  fireEvent.change(screen.getByLabelText("Email address"), { target: { value: email } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: password } });
}

async function submit() {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  });
}

describe("RegisterForm (s34)", () => {
  beforeEach(() => {
    push.mockReset();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
  });

  it("on success keeps the address in sessionStorage and opens the inbox page without it in the URL", async () => {
    fetchMock.mockResolvedValue(response(201, { message: "ok" }));
    render(<RegisterForm />);
    fill(" new@example.com ", "longenough");
    await submit();

    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: "POST",
      body: JSON.stringify({ email: "new@example.com", password: "longenough" }),
    });
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBe("new@example.com");
    expect(push).toHaveBeenCalledWith("/verify-email");
    expect(screen.queryByText(/Check your email/)).not.toBeInTheDocument();
  });

  it("shows the password hint and a field error below 8 characters", async () => {
    render(<RegisterForm />);
    const password = screen.getByLabelText("Password");
    expect(password).toHaveAccessibleDescription("At least 8 characters.");

    fill("new@example.com", "short");
    await submit();

    expect(fetchMock).not.toHaveBeenCalled();
    expect(password).toHaveAttribute("aria-invalid", "true");
    expect(password).toHaveFocus();
  });

  it("asks for the email when it is empty", async () => {
    render(<RegisterForm />);
    fill("", "longenough");
    await submit();

    expect(fetchMock).not.toHaveBeenCalled();
    const email = screen.getByLabelText("Email address");
    expect(email).toHaveAttribute("aria-invalid", "true");
    expect(email).toHaveAccessibleDescription("Enter your email address.");
  });

  it("shows the server message in an alert", async () => {
    fetchMock.mockResolvedValue(
      response(409, { detail: { error: { code: "EMAIL_TAKEN", message: "An account with this email already exists." } } })
    );
    render(<RegisterForm />);
    fill("new@example.com", "longenough");
    await submit();

    expect(await screen.findByRole("alert")).toHaveTextContent("An account with this email already exists.");
    expect(push).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBeNull();
  });

  it("says the server could not be reached on a network error", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    render(<RegisterForm />);
    fill("new@example.com", "longenough");
    await submit();

    expect(await screen.findByRole("alert")).toHaveTextContent(/could not be reached/);
  });

  it("prefills the address kept by Wrong email?", () => {
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "kept@example.com");
    render(<RegisterForm />);
    expect(screen.getByLabelText("Email address")).toHaveValue("kept@example.com");

    fireEvent.change(screen.getByLabelText("Email address"), { target: { value: "other@example.com" } });
    expect(screen.getByLabelText("Email address")).toHaveValue("other@example.com");
  });

  it("sends once for two quick submits", async () => {
    fetchMock.mockReturnValue(new Promise(() => {}));
    render(<RegisterForm />);
    fill("new@example.com", "longenough");
    const form = screen.getByLabelText("Password").closest("form")!;
    await act(async () => {
      fireEvent.submit(form);
      fireEvent.submit(form);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("allows another submit after a refusal", async () => {
    fetchMock.mockResolvedValueOnce(response(400, { detail: { error: { message: "No." } } }));
    render(<RegisterForm />);
    fill("new@example.com", "longenough");
    await submit();
    await screen.findByRole("alert");
    fetchMock.mockResolvedValueOnce(response(201));
    await submit();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
