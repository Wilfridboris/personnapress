import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { fetchAPI } from "@/lib/api";
import { SIGNUP_EMAIL_KEY } from "@/lib/signupEmail";
import { LoginForm } from "@/app/(auth)/login/LoginForm";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));

vi.mock("@/lib/api", () => ({
  fetchAPI: vi.fn(),
  APIError: class APIError extends Error {
    code: string;
    constructor(message: string, code: string) {
      super(message);
      this.code = code;
    }
  },
}));

describe("LoginForm", () => {
  it("links to the forgot password page", () => {
    render(<LoginForm />);
    const link = screen.getByRole("link", { name: "Forgot password?" });
    expect(link).toHaveAttribute("href", "/forgot-password");
    expect(link.className).toContain("text-graphite");
  });

  it("keeps the password field labelled", () => {
    render(<LoginForm />);
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
  });

  it("shows the deleted notice as a status line", () => {
    render(<LoginForm deleted />);
    expect(screen.getByRole("status")).toHaveTextContent("Your account is deleted.");
  });

  it("shows no notice by default", () => {
    render(<LoginForm />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("drops ?deleted=1 from the address but keeps the notice", () => {
    const spy = vi.spyOn(window.history, "replaceState");
    render(<LoginForm deleted />);
    expect(spy).toHaveBeenCalledWith(window.history.state, "", "/login");
    expect(screen.getByRole("status")).toHaveTextContent("Your account is deleted.");
    spy.mockRestore();
  });

  it("leaves the address alone without the notice", () => {
    const spy = vi.spyOn(window.history, "replaceState");
    render(<LoginForm />);
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });

  it("forgets the sign-up address after a successful login", async () => {
    window.sessionStorage.setItem(SIGNUP_EMAIL_KEY, "new@example.com");
    vi.mocked(fetchAPI).mockResolvedValueOnce({} as never);
    render(<LoginForm />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "new@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "longenough" } });
    await act(async () => {
      fireEvent.submit(screen.getByLabelText("Password").closest("form")!);
    });
    expect(window.sessionStorage.getItem(SIGNUP_EMAIL_KEY)).toBeNull();
  });
});
