import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import LoginPage from "@/app/(auth)/login/page";
import RegisterPage from "@/app/(auth)/register/page";
import VerifyEmailPage from "@/app/(auth)/verify-email/page";
import OnboardingPage from "@/app/onboarding/page";
import { QueryWrapper } from "./queryWrapper";

const nav = vi.hoisted(() => ({ push: vi.fn(), cookies: {} as Record<string, string> }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, refresh: vi.fn(), replace: vi.fn() }),
}));
vi.mock("next/headers", () => ({
  cookies: async () => ({
    has: (name: string) => name in nav.cookies,
    get: (name: string) => (name in nav.cookies ? { value: nav.cookies[name] } : undefined),
  }),
  headers: async () => new Headers(),
}));
vi.mock("@/components/onboarding/OnboardingFlow", () => ({
  OnboardingFlow: ({ returnPath }: { returnPath: string | null }) => <p>returns to {String(returnPath)}</p>,
}));

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({}, { status: 201 })));
  nav.push.mockReset();
  nav.cookies = {};
  window.sessionStorage.clear();
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

type Next = string | string[] | undefined;
const params = (next: Next) => ({ searchParams: Promise.resolve(next === undefined ? {} : { next }) });

async function signUp() {
  fireEvent.change(screen.getByLabelText("Email address"), { target: { value: "new@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "longenough" } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  });
}

function googleAddress(button: string): string {
  const location = { href: "" };
  vi.stubGlobal("location", location);
  fireEvent.click(screen.getByRole("button", { name: button }));
  return location.href;
}

describe("signing up with a key", () => {
  it.each([
    ["ai-agents", "Create an account to set up AI agents."],
    ["ai-agents-cursor", "Create an account to set up AI agents."],
    ["connect-app", "Create an account to connect your AI app."],
  ])("%s goes to the inbox page, Google and Log in", async (key, notice) => {
    render(await RegisterPage(params(key)));
    expect(screen.getByText(notice)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Log in." })).toHaveAttribute("href", `/login?next=${key}`);
    await signUp();
    expect(nav.push).toHaveBeenCalledExactlyOnceWith(`/verify-email?next=${key}`);
    expect(googleAddress("Sign up with Google")).toBe(`/api/auth/google/initiate?next=${key}`);
  });

  it("goes from the login page to Create one.", async () => {
    render(await LoginPage(params("ai-agents-cursor")), { wrapper: QueryWrapper });
    expect(screen.getByRole("link", { name: "Create one." })).toHaveAttribute("href", "/register?next=ai-agents-cursor");
  });

  it("survives Wrong email?, from the address or from the cookie", async () => {
    window.sessionStorage.setItem("signup_email", "new@example.com");
    const { unmount } = render(await VerifyEmailPage({ searchParams: Promise.resolve({ email: "a@b.co", next: "ai-agents" }) }));
    expect(screen.getByRole("link", { name: "Wrong email?" })).toHaveAttribute("href", "/register?next=ai-agents");
    unmount();
    nav.cookies.login_return = "ai-agents-cursor";
    render(await VerifyEmailPage({ searchParams: Promise.resolve({ email: "a@b.co" }) }));
    expect(screen.getByRole("link", { name: "Wrong email?" })).toHaveAttribute("href", "/register?next=ai-agents-cursor");
  });

  it("gives onboarding the page to end on, never an address from the cookie", async () => {
    for (const [cookie, path] of [
      ["ai-agents-cursor", "/account/ai-agents?app=cursor"],
      ["connect-app", "/oauth/consent"],
      ["//evil.example", "null"],
      ["/account/ai-agents", "null"],
    ]) {
      nav.cookies.login_return = cookie;
      const { unmount } = render(await OnboardingPage());
      expect(screen.getByText(`returns to ${path}`)).toBeInTheDocument();
      unmount();
    }
  });
});

describe("signing up without a key", () => {
  const WITHOUT: [string, Next, string][] = [
    ["no key", undefined, "true"],
    ["an unknown key", "https://evil.example", "true"],
    ["a path", "/account/ai-agents", "true"],
    ["two keys", ["ai-agents", "ai-agents"], "true"],
    ["the feature switched off", "ai-agents", "false"],
  ];

  it.each(WITHOUT)("with %s is the page it was before", async (_name, next, on) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", on);
    render(await RegisterPage(params(next)));
    expect(screen.queryByText(/AI agents/)).toBeNull();
    expect(screen.getByRole("link", { name: "Log in." })).toHaveAttribute("href", "/login");
    await signUp();
    expect(nav.push).toHaveBeenCalledExactlyOnceWith("/verify-email");
    expect(googleAddress("Sign up with Google")).toBe("/api/auth/google/initiate");
  });

  it.each(WITHOUT)("with %s, the login and inbox pages lead to the plain sign-up", async (_name, next, on) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", on);
    const { unmount } = render(await LoginPage(params(next)), { wrapper: QueryWrapper });
    expect(screen.getByRole("link", { name: "Create one." })).toHaveAttribute("href", "/register");
    unmount();
    render(await VerifyEmailPage({ searchParams: Promise.resolve({ email: "a@b.co", next }) }));
    expect(screen.getByRole("link", { name: "Wrong email?" })).toHaveAttribute("href", "/register");
  });

  it("onboarding ends where it always did", async () => {
    render(await OnboardingPage());
    expect(screen.getByText("returns to null")).toBeInTheDocument();
  });

  it("removes the key of an earlier sign-up that did not finish", async () => {
    nav.cookies.login_return = "ai-agents";
    render(await RegisterPage(params(undefined)));
    await signUp();
    // proxy.ts removes the cookie for an empty key.
    expect(nav.push).toHaveBeenCalledExactlyOnceWith("/verify-email?next=");
  });
});
