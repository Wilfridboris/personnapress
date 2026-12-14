import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ClientListItem } from "@/lib/types";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";

// Batch 15 (s43): the app shell (sidebar, mobile top bar, drawer, skip link)
// is on every listed page, so it is checked once here.

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/api", () => ({
  clientsApi: {
    list: vi.fn().mockResolvedValue({
      clients: [
        { id: "c1", name: "Acme" },
        { id: "c2", name: "Globex" },
      ],
      plan_at_limit: false,
      plan_tier: "growth",
      client_limit: 5,
    }),
  },
  // One named state: a Growth plan on trial with time left (status and
  // details agree), so the trial banner and nudge render too.
  subscriptionsApi: {
    getStatus: vi.fn().mockResolvedValue({ status: "trialing" }),
    getMe: vi.fn().mockResolvedValue({
      plan_tier: "growth",
      status: "trialing",
      campaigns_used: 2,
      clients_count: 2,
      image_gen_used: 0,
      roadmaps_used: 0,
      billing_cycle_start: "2026-12-01T00:00:00Z",
      billing_cycle_end: "2099-01-01T00:00:00Z",
      trial_ends_at: "2099-01-01T00:00:00Z",
      plan_limits: { clients: 5, campaigns: 50, image_gens: 10, roadmaps: 4 },
    }),
  },
  APIError: class APIError extends Error {},
}));

import { AppShell, MAIN_CONTENT_ID } from "@/components/layout/AppShell";
import { useUIStore } from "@/lib/stores/useUIStore";
import { useClientStore } from "@/lib/stores/useClientStore";

function renderShell() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AppShell>
        <h1>Dashboard</h1>
      </AppShell>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useUIStore.setState({ isMobileDrawerOpen: false, isCreateDialogOpen: false });
  useClientStore.setState({
    clients: [{ id: "c1", name: "Acme" }] as ClientListItem[],
    activeClientId: "c1",
    isInitialized: true,
    loadFailed: false,
  });
});

describe("App shell a11y (Growth trial with time left)", { timeout: A11Y_TIMEOUT }, () => {
  it("sidebar, top bar and content", async () => {
    const { container } = renderShell();
    await waitFor(() => expect(useClientStore.getState().clients).toHaveLength(2));
    expect(screen.getByRole("heading", { level: 1, name: "Dashboard" })).toBeInTheDocument();
    expect(screen.getByRole("main")).not.toHaveAttribute("inert");
    await expectNoSeriousViolations(container);
  });

  it("with the mobile drawer open", async () => {
    renderShell();
    await waitFor(() => expect(useClientStore.getState().clients).toHaveLength(2));
    act(() => useUIStore.getState().openMobileDrawer());
    await screen.findByRole("dialog");
    expect(screen.getByRole("main", { hidden: true })).toHaveAttribute("inert");
    await expectNoSeriousViolations(document.body);
  });

  it("starts with a skip link to the main content (WCAG 2.4.1)", async () => {
    const { container } = renderShell();
    await waitFor(() => expect(useClientStore.getState().clients).toHaveLength(2));
    const skip = screen.getByRole("link", { name: "Skip to content" });
    expect(container.querySelector("a, button")).toBe(skip);
    expect(skip).toHaveAttribute("href", `#${MAIN_CONTENT_ID}`);
    expect(skip).toHaveClass("sr-only", "focus:not-sr-only");
    const main = screen.getByRole("main");
    expect(main).toHaveAttribute("id", MAIN_CONTENT_ID);
    expect(main).toHaveAttribute("tabindex", "-1");
  });

  it("the skip link focuses main without changing the address or history", async () => {
    renderShell();
    await waitFor(() => expect(useClientStore.getState().clients).toHaveLength(2));
    const hashBefore = window.location.hash;
    const historyBefore = window.history.length;
    const skip = screen.getByRole("link", { name: "Skip to content" });
    skip.focus();
    // fireEvent returns false when the handler called preventDefault.
    expect(fireEvent.click(skip)).toBe(false);
    expect(screen.getByRole("main")).toHaveFocus();
    expect(window.location.hash).toBe(hashBefore);
    expect(window.history.length).toBe(historyBefore);
  });

  it("offers no skip link while the mobile drawer is open (main is inert)", async () => {
    renderShell();
    await waitFor(() => expect(useClientStore.getState().clients).toHaveLength(2));
    act(() => useUIStore.getState().openMobileDrawer());
    await screen.findByRole("dialog");
    expect(screen.queryByRole("link", { name: "Skip to content", hidden: true })).toBeNull();
    act(() => useUIStore.getState().closeMobileDrawer());
    expect(screen.getByRole("link", { name: "Skip to content" })).toBeInTheDocument();
  });
});
