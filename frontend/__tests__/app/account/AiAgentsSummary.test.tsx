import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { APIError } from "@/lib/api";
import type { AgentToken } from "@/lib/types";
import { AccountClient } from "@/app/(app)/account/AccountClient";
import { expectNoSeriousViolations } from "../../a11y/axe";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));
const api = vi.hoisted(() => ({ list: vi.fn(), apps: vi.fn(), plan: vi.fn(), me: vi.fn() }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  agentTokensApi: { list: api.list },
  connectedAppsApi: { list: api.apps },
  subscriptionsApi: { getMe: api.plan },
  accountApi: { getMe: api.me },
  fetchAPI: vi.fn().mockRejectedValue(new Error("not stubbed")),
}));

const FULL: AgentToken = {
  id: "a",
  name: "Cursor",
  token_prefix: "ppa_k3Jd",
  scope: "full",
  expires_at: null,
  revoked_at: null,
  last_used_at: null,
  created_at: "2026-12-01T00:00:00",
};

function renderAccount() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <main>
        <AccountClient />
      </main>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", "true");
  api.list.mockReset().mockResolvedValue({ items: [] });
  api.apps.mockReset().mockResolvedValue({ items: [] });
  api.plan.mockResolvedValue({
    plan_tier: "growth",
    status: "active",
    campaigns_used: 3,
    clients_count: 1,
    image_gen_used: 2,
    roadmaps_used: 0,
    billing_cycle_start: "2026-12-01T00:00:00",
    billing_cycle_end: "2026-12-31T00:00:00",
    plan_limits: { campaigns: 30, clients: 5, image_gens: 30, roadmaps: 4 },
  });
  api.me.mockResolvedValue({ email: "owner@example.com", has_password: true });
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  vi.unstubAllEnvs();
  window.history.replaceState(null, "", "/");
});

describe("AI agents on Account", () => {
  it("1a: with no access, offers to set it up", async () => {
    const { container } = renderAccount();
    const link = await screen.findByRole("link", { name: "Set up AI agents" });
    expect(link).toHaveAttribute("href", "/account/ai-agents");
    expect(screen.getByText("No AI app has access yet.")).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Profile",
      "AI agents",
      "Plan and usage",
      "Billing",
    ]);
    await expectNoSeriousViolations(container);
  }, 20_000);

  it("1b: says a Full access token can publish without review", async () => {
    api.list.mockResolvedValue({ items: [FULL] });
    renderAccount();
    expect(
      await screen.findByText("1 token has access. 1 can publish without your review."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Manage AI agents" })).toBeInTheDocument();
  });

  it("counts the apps that signed in", async () => {
    const app = { id: "c", name: "ChatGPT", redirect: { kind: "web", host: "chatgpt.com" }, scope: "draft", created_at: "2026-12-01T00:00:00", last_used_at: null, expired: false };
    api.list.mockResolvedValue({ items: [FULL] });
    api.apps.mockResolvedValue({ items: [app, { ...app, id: "d" }] });
    renderAccount();
    expect(
      await screen.findByText("2 apps and 1 token have access. 1 can publish without your review."),
    ).toBeInTheDocument();
  });

  it("does not call it no access when only one of the two lists loaded", async () => {
    api.apps.mockRejectedValue(new Error("boom"));
    renderAccount();
    expect(await screen.findByText("We could not check which AI apps have access.")).toBeInTheDocument();
    expect(screen.queryByText("No AI app has access yet.")).toBeNull();
  });

  it("says nothing while the server has the feature off", async () => {
    api.apps.mockRejectedValue(new APIError("Not Found", "UNKNOWN", 404));
    renderAccount();
    expect(await screen.findByRole("link", { name: "Manage AI agents" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByLabelText("Loading who has access")).toBeNull());
    expect(screen.queryByText(/We could not check|has access|No AI app/)).toBeNull();
  });

  it("1c: a failed check is plain text and leaves the rest of Account alone", async () => {
    api.list.mockRejectedValue(new Error("boom"));
    renderAccount();
    const line = await screen.findByText("We could not check which AI apps have access.");
    expect(line.closest('[role="alert"], [role="status"]')).toBeNull();
    expect(screen.getByRole("link", { name: "Manage AI agents" })).toHaveAttribute("href", "/account/ai-agents");
    expect(await screen.findByText("owner@example.com")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Change plan" })).toBeInTheDocument();
  });

  it("says when a later check failed instead of showing the old answer as current", async () => {
    api.list.mockResolvedValue({ items: [FULL] });
    renderAccount();
    await screen.findByText("1 token has access. 1 can publish without your review.");
    expect(screen.queryByText(/may be out of date/)).toBeNull();
    api.list.mockRejectedValue(new Error("boom"));
    act(() => void window.dispatchEvent(new Event("focus")));
    expect(await screen.findByText("We could not check for changes, so this may be out of date.")).toBeInTheDocument();
  });

  it.each(["choose-plan", "billing"])("lands on #%s once more when the AI agents line comes in late", async (hash) => {
    let answer!: (value: unknown) => void;
    api.list.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    window.history.replaceState(null, "", `/account#${hash}`);
    renderAccount();
    await waitFor(() => expect(document.getElementById(`${hash}-heading`)).toHaveFocus());
    const scroll = vi.mocked(Element.prototype.scrollIntoView);
    expect(scroll.mock.contexts).toEqual([document.getElementById(hash)]);
    await act(async () => answer({ items: [FULL] }));
    expect(scroll.mock.contexts).toEqual([document.getElementById(hash), document.getElementById(hash)]);
  });

  it("leaves people who moved on where they are", async () => {
    let answer!: (value: unknown) => void;
    api.list.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    window.history.replaceState(null, "", "/account#billing");
    renderAccount();
    await waitFor(() => expect(document.getElementById("billing-heading")).toHaveFocus());
    act(() => screen.getByRole("button", { name: "Export my data" }).focus());
    await act(async () => answer({ items: [FULL] }));
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["ai-agents", "AI agents"],
    ["profile", "Profile"],
    ["choose-plan", "Plan and usage"],
    ["billing", "Billing"],
  ])("1d: #%s focuses its heading", async (hash, heading) => {
    window.history.replaceState(null, "", `/account#${hash}`);
    renderAccount();
    await waitFor(() => expect(screen.getByRole("heading", { level: 2, name: heading })).toHaveFocus());
  });

  it.each(["", "false", "1"])("is hidden and asks for nothing while the switch is %j", async (value) => {
    vi.stubEnv("NEXT_PUBLIC_AI_AGENTS_ENABLED", value);
    window.history.replaceState(null, "", "/account#ai-agents");
    renderAccount();
    await screen.findByText("owner@example.com");
    await act(async () => {});
    expect(screen.queryByRole("heading", { name: "AI agents" })).toBeNull();
    expect(api.list).not.toHaveBeenCalled();
    expect(api.apps).not.toHaveBeenCalled();
  });
});
