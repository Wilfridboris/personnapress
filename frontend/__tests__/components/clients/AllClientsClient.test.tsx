/** /clients is All clients: the user's Clients as kit Cards, plus the fixed connection notice. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { AllClientsClient } from "@/components/clients/AllClientsClient";
import { useClientStore } from "@/lib/stores/useClientStore";
import type { ClientListItem } from "@/lib/types";

const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/clients",
}));

const list = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ clientsApi: { list } }));

const plan = vi.hoisted(() => ({ blocked: null as string | null }));
vi.mock("@/hooks/useSubscription", () => ({ usePlanBlockedReason: () => plan.blocked }));

const BANNED = /[—–!]|--|please|successfully/i;

function item(overrides: Partial<ClientListItem> = {}): ClientListItem {
  return {
    id: "client-a",
    name: "Acme",
    website_url: "https://www.acme.com",
    brand_voice_profile_status: "ready",
    campaign_count: 12,
    ...overrides,
  };
}

const ACME = item();
const BETA = item({
  id: "client-b",
  name: "Beta Co",
  website_url: null,
  brand_voice_profile_status: "analyzing",
  campaign_count: 1,
});

function setStore(state: Partial<ReturnType<typeof useClientStore.getState>> = {}) {
  useClientStore.setState({
    clients: [ACME, BETA],
    activeClientId: "client-a",
    isInitialized: true,
    loadFailed: false,
    planAtLimit: false,
    clientLimit: 3,
    ...state,
  });
}

describe("AllClientsClient", () => {
  beforeEach(() => {
    replace.mockClear();
    list.mockReset();
    // The refresh never lands unless a test resolves it.
    list.mockReturnValue(new Promise(() => {}));
    setStore();
    plan.blocked = null;
  });

  it("is the All clients page with New client, and never redirects", () => {
    render(<AllClientsClient />);
    expect(screen.getByRole("heading", { level: 1, name: "All clients" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
    expect(replace).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("lists each Client as a card with website, Campaign count, brand voice status and the active one", () => {
    render(<AllClientsClient />);
    const cards = within(screen.getByRole("list", { name: "Clients" })).getAllByRole("listitem");
    expect(cards).toHaveLength(2);

    const [acme, beta] = cards;
    expect(within(acme).getByRole("link", { name: "Acme" })).toHaveAttribute("href", "/clients/client-a");
    expect(acme).toHaveTextContent("acme.com");
    expect(acme).toHaveTextContent("12 Campaigns");
    expect(acme).toHaveTextContent("Brand voice ready");
    expect(acme).toHaveTextContent("Active");
    expect(acme.className).toContain("bg-highlighter");

    expect(within(beta).getByRole("link", { name: "Beta Co" })).toHaveAttribute("href", "/clients/client-b");
    expect(beta).toHaveTextContent("No website");
    expect(beta).toHaveTextContent("1 Campaign");
    expect(beta).not.toHaveTextContent("1 Campaigns");
    expect(beta).toHaveTextContent("Building brand voice");
    expect(beta).not.toHaveTextContent("Active");
    expect(document.body.textContent ?? "").not.toMatch(BANNED);
  });

  it("makes a Client active when it is opened", () => {
    render(<AllClientsClient />);
    fireEvent.click(screen.getByRole("link", { name: "Beta Co" }));
    expect(useClientStore.getState().activeClientId).toBe("client-b");
  });

  it("refreshes the list from the API on arrival", async () => {
    list.mockResolvedValue({
      clients: [item({ campaign_count: 13 })],
      plan_at_limit: false,
      plan_tier: "growth",
      client_limit: 3,
    });
    render(<AllClientsClient />);
    await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(1));
    expect(screen.getByRole("listitem")).toHaveTextContent("13 Campaigns");
  });

  it("offers See plans instead of New client at the client limit", () => {
    setStore({ planAtLimit: true, clientLimit: 2 });
    render(<AllClientsClient />);
    expect(screen.getByText("2 of 2 Clients used.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
    expect(screen.queryByRole("link", { name: "New client" })).not.toBeInTheDocument();
  });

  it("shows the Clients usage in the header below the limit too", () => {
    render(<AllClientsClient />);
    expect(screen.getByText("2 of 3 Clients used.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New client" })).toHaveAttribute("href", "/clients/new");
  });

  it("shows no usage line on an unlimited plan", () => {
    setStore({ clientLimit: 999_999 });
    render(<AllClientsClient />);
    expect(screen.queryByText(/Clients used/)).toBeNull();
  });

  it("disables New client with the reason when the plan is blocked", () => {
    plan.blocked = "Payment due.";
    setStore({ planAtLimit: true });
    render(<AllClientsClient />);
    const newClient = screen.getByRole("link", { name: "New client" });
    expect(newClient).toHaveAttribute("aria-disabled", "true");
    expect(newClient).toHaveAccessibleDescription("Payment due.");
  });

  it("disables the empty-state New client with the reason when the plan is blocked", () => {
    plan.blocked = "Your trial has ended.";
    setStore({ clients: [], activeClientId: null });
    render(<AllClientsClient />);
    const links = screen.getAllByRole("link", { name: "New client" });
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link).toHaveAttribute("aria-disabled", "true");
      expect(link).toHaveAccessibleDescription("Your trial has ended.");
    }
  });

  it("invites a first Client when there are none", () => {
    setStore({ clients: [], activeClientId: null });
    render(<AllClientsClient />);
    expect(screen.getByRole("heading", { name: "No clients yet." })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "New client" }).length).toBeGreaterThan(0);
  });

  it("shows a skeleton until the list is known", () => {
    setStore({ isInitialized: false, clients: [] });
    render(<AllClientsClient />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading clients");
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });

  it("says when the list did not load and retries", async () => {
    setStore({ clients: [], loadFailed: true });
    render(<AllClientsClient />);
    expect(screen.getByRole("alert")).toHaveTextContent("Your clients did not load.");
    list.mockResolvedValueOnce({ clients: [ACME], plan_at_limit: false, plan_tier: "growth", client_limit: 3 });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByRole("link", { name: "Acme" })).toBeInTheDocument());
    expect(useClientStore.getState().loadFailed).toBe(false);
  });

  it("shows the load-failed alert when the first refresh fails with nothing in the store", async () => {
    setStore({ clients: [], isInitialized: false, loadFailed: false });
    list.mockRejectedValueOnce(new Error("offline"));
    render(<AllClientsClient />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Your clients did not load.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("keeps the list on screen when a refresh fails", async () => {
    list.mockRejectedValueOnce(new Error("offline"));
    render(<AllClientsClient />);
    await waitFor(() => expect(list).toHaveBeenCalled());
    expect(screen.getByRole("link", { name: "Acme" })).toBeInTheDocument();
    expect(useClientStore.getState().loadFailed).toBe(false);
  });

  it("ignores a refresh that lands after the page has gone", async () => {
    let resolve!: (value: unknown) => void;
    list.mockReturnValueOnce(new Promise((r) => { resolve = r; }));
    const { unmount } = render(<AllClientsClient />);
    unmount();
    resolve({ clients: [], plan_at_limit: false, plan_tier: "growth", client_limit: 3 });
    await Promise.resolve();
    await Promise.resolve();
    expect(useClientStore.getState().clients).toHaveLength(2);
  });

  describe("connection notice", () => {
    it("leads with the fixed notice and links to the active Client's Connections tab", () => {
      render(<AllClientsClient connectionError />);
      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent("The connection did not finish");
      expect(alert).toHaveTextContent(
        "PersonnaPress could not tell which client this sign-in was for, so nothing was connected. This can happen when the sign-in takes too long or is finished in another tab. Open the client's connections and connect again.",
      );
      expect(alert.textContent ?? "").not.toMatch(BANNED);
      expect(within(alert).getByRole("link", { name: "Open connections" })).toHaveAttribute(
        "href",
        "/clients/client-a?tab=connections",
      );
      // The list still follows, so another Client can be opened.
      expect(screen.getByRole("link", { name: "Acme" })).toBeInTheDocument();
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    });

    it("has no action without an active Client", () => {
      setStore({ clients: [], activeClientId: null });
      render(<AllClientsClient connectionError />);
      expect(within(screen.getByRole("alert")).queryByRole("link")).not.toBeInTheDocument();
    });

    it("shows no action until the client list is initialized, then the right one", () => {
      setStore({ isInitialized: false });
      render(<AllClientsClient connectionError />);
      const alert = screen.getByRole("alert");
      expect(within(alert).queryByRole("link")).not.toBeInTheDocument();
      act(() => useClientStore.setState({ isInitialized: true }));
      expect(within(screen.getByRole("alert")).getByRole("link", { name: "Open connections" })).toBeInTheDocument();
    });
  });
});
