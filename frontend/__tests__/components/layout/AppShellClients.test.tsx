/** The saved active Client is checked against the loaded Client list. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/layout/sidebar", () => ({ Sidebar: () => null }));
vi.mock("@/components/layout/MobileTopBar", () => ({ MobileTopBar: () => null }));
vi.mock("@/components/layout/MobileDrawer", () => ({ MobileDrawer: () => null }));
vi.mock("@/components/layout/TrialNudgeToast", () => ({ TrialNudgeToast: () => null }));
vi.mock("@/components/layout/TrialBanner", () => ({ TrialBanner: () => null }));
vi.mock("@/components/common/UpgradePromptModal", () => ({ UpgradePromptModal: () => null }));
vi.mock("@/components/create/CreateDialog", () => ({ CreateDialog: () => null }));

const list = vi.fn();
vi.mock("@/lib/api", () => ({
  clientsApi: { list: (...args: unknown[]) => list(...args) },
  subscriptionsApi: { getStatus: vi.fn().mockResolvedValue({ status: "active" }) },
}));

import { AppShell } from "@/components/layout/AppShell";
import { useClientStore } from "@/lib/stores/useClientStore";

function clients(...ids: string[]) {
  return {
    clients: ids.map((id) => ({ id, name: `Client ${id}` })),
    plan_at_limit: false,
    plan_tier: "free",
    client_limit: 3,
  };
}

function renderShell() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AppShell>
        <p>content</p>
      </AppShell>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  list.mockReset();
  useClientStore.setState({ clients: [], activeClientId: null, isInitialized: false, loadFailed: false });
});

describe("AppShell active Client", () => {
  it("keeps a saved id that is in the list", async () => {
    useClientStore.setState({ activeClientId: "b" });
    list.mockResolvedValueOnce(clients("a", "b"));
    renderShell();
    await waitFor(() => expect(useClientStore.getState().isInitialized).toBe(true));
    expect(useClientStore.getState().activeClientId).toBe("b");
  });

  it("replaces a saved id that is not in the list with the first Client", async () => {
    useClientStore.setState({ activeClientId: "gone" });
    list.mockResolvedValueOnce(clients("a", "b"));
    renderShell();
    await waitFor(() => expect(useClientStore.getState().isInitialized).toBe(true));
    expect(useClientStore.getState().activeClientId).toBe("a");
  });

  it("clears a saved id when there are no Clients", async () => {
    useClientStore.setState({ activeClientId: "gone" });
    list.mockResolvedValueOnce(clients());
    renderShell();
    await waitFor(() => expect(useClientStore.getState().isInitialized).toBe(true));
    expect(useClientStore.getState().activeClientId).toBeNull();
  });

  it("keeps the saved id while the list is loading and when it fails", async () => {
    useClientStore.setState({ activeClientId: "saved" });
    let fail: (err: Error) => void = () => {};
    list.mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
    renderShell();
    expect(useClientStore.getState().activeClientId).toBe("saved");
    fail(new Error("down"));
    await waitFor(() => expect(useClientStore.getState().loadFailed).toBe(true));
    expect(useClientStore.getState().activeClientId).toBe("saved");
  });
});
