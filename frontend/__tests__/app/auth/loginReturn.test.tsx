import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fetchAPI } from "@/lib/api";
import { useClientStore } from "@/lib/stores/useClientStore";
import ForgotPasswordPage from "@/app/(auth)/forgot-password/page";
import LoginPage from "@/app/(auth)/login/page";

const nav = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn(), session: true }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, refresh: nav.refresh, replace: vi.fn() }),
}));
vi.mock("next/headers", () => ({ cookies: async () => ({ has: () => nav.session }) }));
vi.mock("@/lib/api", () => ({ fetchAPI: vi.fn(), APIError: class extends Error {} }));

let queryClient: QueryClient;

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
  nav.push.mockReset();
  nav.refresh.mockReset();
  nav.session = true;
  queryClient = new QueryClient();
  window.history.replaceState(null, "", "/login");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

async function open(params: { next?: string; error?: string } = {}) {
  render(
    <QueryClientProvider client={queryClient}>
      {await LoginPage({ searchParams: Promise.resolve(params) })}
    </QueryClientProvider>,
  );
}

async function submit() {
  await act(async () => {
    fireEvent.submit(screen.getByLabelText("Password").closest("form")!);
  });
}

describe("signing in again to create a token", () => {
  it.each([
    ["ai-agents", "/account/ai-agents"],
    ["connect-app", "/oauth/consent"],
    ["/oauth/consent", "/dashboard"],
    [undefined, "/dashboard"],
    ["https://evil.example", "/dashboard"],
    ["/account/ai-agents", "/dashboard"],
  ])("?next=%s leads to %s", async (next, path) => {
    vi.mocked(fetchAPI).mockResolvedValueOnce({} as never);
    await open({ next });
    await submit();
    expect(nav.push).toHaveBeenCalledExactlyOnceWith(path);
  });

  it.each([
    [false, "Log in to finish connecting your AI app."],
    [true, "Sign in again to finish connecting your AI app."],
  ])("says why the page is open for an app that waits, signed in: %s", async (session, notice) => {
    nav.session = session;
    await open({ next: "connect-app" });
    expect(screen.getByText(notice)).toBeInTheDocument();
    expect(screen.queryByText(/access token|set up AI agents/)).toBeNull();
    expect(screen.getByRole("link", { name: "Forgot password?" })).toHaveAttribute("href", "/forgot-password?next=connect-app");
  });

  it("ignores the key while the feature is switched off", async () => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "false");
    vi.mocked(fetchAPI).mockResolvedValueOnce({} as never);
    await open({ next: "ai-agents" });
    expect(screen.queryByText(/access token/)).toBeNull();
    await submit();
    expect(nav.push).toHaveBeenCalledExactlyOnceWith("/dashboard");
  });

  it("drops the last account's data before it leaves the page", async () => {
    queryClient.setQueryData(["agent-tokens"], { items: ["someone else's"] });
    useClientStore.setState({
      clients: [{ id: "c1", name: "Someone else's" }] as never,
      activeClientId: "c1",
      isInitialized: true,
      planTier: "scale",
    });
    let atPush: unknown;
    nav.push.mockImplementation(() => {
      const { clients, isInitialized, planTier, activeClientId } = useClientStore.getState();
      atPush = { cached: queryClient.getQueryCache().getAll().length, clients, isInitialized, planTier, activeClientId };
    });

    // A refused sign-in keeps everything.
    vi.mocked(fetchAPI).mockRejectedValueOnce(new Error("Invalid email or password."));
    await open();
    await submit();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(1);

    vi.mocked(fetchAPI).mockResolvedValueOnce({} as never);
    await submit();
    // The saved Client choice stays: AppShell checks it against the new list.
    expect(atPush).toEqual({ cached: 0, clients: [], isInitialized: false, planTier: "", activeClientId: "c1" });
  });
});

describe("what the login page says with the key", () => {
  it("explains the second sign-in and keeps the key on Forgot password", async () => {
    await open({ next: "ai-agents" });
    expect(screen.getByText("Sign in again to create an access token.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Forgot password?" })).toHaveAttribute("href", "/forgot-password?next=ai-agents");
    // It would lead to the Dashboard while signed in.
    expect(screen.queryByRole("link", { name: "Create one." })).toBeNull();
  });

  it("does not say again to someone who is signed out", async () => {
    nav.session = false;
    await open({ next: "ai-agents" });
    expect(screen.getByText("Log in to set up AI agents.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create one." })).toBeInTheDocument();
  });

  it("is the usual page without the key, whatever ?error= says", async () => {
    await open({ error: "oauth_failed" });
    expect(screen.queryByText(/access token|AI agents|Google did not finish/)).toBeNull();
    expect(screen.getByRole("link", { name: "Forgot password?" })).toHaveAttribute("href", "/forgot-password");
    expect(screen.getByRole("link", { name: "Create one." })).toBeInTheDocument();
  });

  it("says when Google did not finish, once, and keeps the key", async () => {
    window.history.replaceState(null, "", "/login?next=ai-agents&error=oauth_failed");
    await open({ next: "ai-agents", error: "oauth_failed" });
    expect(screen.getByRole("alert")).toHaveTextContent("Signing in with Google did not finish. Try again.");
    expect(window.location.search).toBe("?next=ai-agents");
  });

  it.each([
    ["ai-agents", "/api/auth/google/initiate?next=ai-agents"],
    [undefined, "/api/auth/google/initiate"],
    ["//evil.example", "/api/auth/google/initiate"],
  ])("the Google button with next=%s opens %s", async (next, href) => {
    await open({ next });
    const location = { href: "" };
    vi.stubGlobal("location", location);
    fireEvent.click(screen.getByRole("button", { name: "Sign in with Google" }));
    expect(location.href).toBe(href);
  });

  it.each([
    ["ai-agents", "/login?next=ai-agents"],
    ["nope", "/login"],
    [undefined, "/login"],
  ])("Forgot password with next=%s goes back to %s", async (next, href) => {
    render(await ForgotPasswordPage({ searchParams: Promise.resolve({ next }) }));
    expect(screen.getByRole("link", { name: "Back to log in" })).toHaveAttribute("href", href);
  });
});
