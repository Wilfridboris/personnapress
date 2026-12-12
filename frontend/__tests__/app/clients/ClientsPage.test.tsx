/** The /clients server page: All clients; an `error` value adds the fixed notice. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import ClientsPage, { metadata } from "@/app/(app)/clients/page";
import { useClientStore } from "@/lib/stores/useClientStore";

const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/clients",
}));
vi.mock("@/lib/api", () => ({ clientsApi: { list: () => new Promise(() => {}) } }));
vi.mock("@/hooks/useSubscription", () => ({ usePlanBlockedReason: () => null }));

beforeEach(() => {
  replace.mockClear();
  useClientStore.setState({
    clients: [
      { id: "client-a", name: "Acme", website_url: null, brand_voice_profile_status: "ready", campaign_count: 2 },
    ],
    activeClientId: "client-a",
    isInitialized: true,
    loadFailed: false,
    planAtLimit: false,
  });
});

describe("ClientsPage", () => {
  it("is titled All clients", () => {
    expect(metadata.title).toBe("All clients");
  });

  it("shows the notice above the list when the URL carries an error", async () => {
    render(await ClientsPage({ searchParams: Promise.resolve({ error: "connection_not_finished" }) }));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("All clients");
    expect(screen.getByRole("alert")).toHaveTextContent("The connection did not finish");
    expect(screen.getByRole("link", { name: "Acme" })).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("never shows the error value itself", async () => {
    render(await ClientsPage({ searchParams: Promise.resolve({ error: "Injected words" }) }));
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toContain("Injected");
  });

  it("lists the Clients without a notice and does not redirect", async () => {
    render(await ClientsPage({ searchParams: Promise.resolve({}) }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Acme" })).toHaveAttribute("href", "/clients/client-a");
    expect(replace).not.toHaveBeenCalled();
  });
});
