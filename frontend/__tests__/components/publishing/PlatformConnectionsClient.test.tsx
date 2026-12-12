import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/api", async (importOriginal) => ({
  APIError: (await importOriginal<typeof import("@/lib/api")>()).APIError,
  publishingApi: {
    listConnections: vi.fn(async () => ({ items: [] })),
    selectMetaPage: vi.fn(),
  },
  clientsApi: { get: vi.fn(async () => ({ id: "client-1", name: "Acme" })) },
}));
vi.mock("@/components/publishing/DeliveryTokensCard", () => ({ DeliveryTokensCard: () => null }));

import { PlatformConnectionsClient } from "@/components/publishing/PlatformConnectionsClient";
import { APIError, publishingApi } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { PlatformConnectionsResponse } from "@/lib/types";

const listConnections = vi.mocked(publishingApi.listConnections);
const CAMPAIGN = "22222222-3333-4444-8555-666666666666";

function renderClient(props: Partial<React.ComponentProps<typeof PlatformConnectionsClient>> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <PlatformConnectionsClient clientId="client-1" {...props} />
    </QueryClientProvider>
  );
}

const selectMetaPage = vi.mocked(publishingApi.selectMetaPage);

function openPicker(
  pages: Array<{ id: string; name: string; has_instagram: boolean; instagram_username: string | null }> = [
    { id: "p1", name: "Acme Bakery", has_instagram: false, instagram_username: null },
  ],
  props: Partial<React.ComponentProps<typeof PlatformConnectionsClient>> = {},
) {
  const options = { clientId: "client-1", pages };
  document.cookie = `meta_page_options=${encodeURIComponent(JSON.stringify(options))}; path=/`;
  window.history.pushState({}, "", "/clients/client-1/connections?meta_picker=1");
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PlatformConnectionsClient clientId="client-1" {...props} />
    </QueryClientProvider>
  );
}

describe("PlatformConnectionsClient Meta page picker", () => {
  beforeEach(() => {
    selectMetaPage.mockReset();
  });

  afterEach(() => {
    document.cookie = "meta_page_options=; max-age=0; path=/";
    window.history.pushState({}, "", "/");
  });

  it("announces a failed page choice through a danger InlineAlert inside the dialog", async () => {
    selectMetaPage.mockRejectedValue(new APIError("This page is not available.", "META_PAGE_UNAVAILABLE"));
    openPicker();
    fireEvent.click(await screen.findByRole("radio", { name: /Acme Bakery/ }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));

    const message = await screen.findByText("This page is not available.");
    const alert = message.closest("[role='alert']") as HTMLElement;
    expect(alert).not.toBeNull();
    expect(alert).toHaveClass("bg-danger-muted", "border-danger");
    expect(alert.className).not.toMatch(/red-/);
    expect(screen.getByRole("dialog")).toContainElement(alert);
  });

  it("shows friendly copy, not the raw message, for an error that is not from the server", async () => {
    selectMetaPage.mockRejectedValue(new TypeError("Failed to fetch"));
    openPicker();
    fireEvent.click(await screen.findByRole("radio", { name: /Acme Bakery/ }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    const message = await screen.findByText("We could not connect this page. Try again.");
    expect(message.closest("[role='alert']")).not.toBeNull();
    expect(screen.queryByText("Failed to fetch")).not.toBeInTheDocument();
  });

  it("never reads @null when a linked Instagram account has no username", async () => {
    openPicker([{ id: "p1", name: "Acme Bakery", has_instagram: true, instagram_username: null }]);
    const option = await screen.findByRole("radio", { name: "Acme Bakery" });
    expect(option).toHaveAccessibleDescription("Linked Instagram account");
    expect(option.textContent).not.toContain("@null");
  });

  it("shows the Facebook mark, and the Instagram mark when one is linked, hidden from screen readers", async () => {
    openPicker([
      { id: "p1", name: "Acme Bakery", has_instagram: false, instagram_username: null },
      { id: "p2", name: "Acme Cafe", has_instagram: true, instagram_username: "acmecafe" },
    ]);
    const bakery = await screen.findByRole("radio", { name: "Acme Bakery" });
    const cafe = screen.getByRole("radio", { name: "Acme Cafe" });
    expect(bakery.querySelectorAll("[aria-hidden='true'] svg")).toHaveLength(1);
    expect(cafe.querySelectorAll("[aria-hidden='true'] svg")).toHaveLength(2);
  });

  it("names the fix when the error has no message of its own", async () => {
    selectMetaPage.mockRejectedValue("boom");
    openPicker();
    fireEvent.click(await screen.findByRole("radio", { name: /Acme Bakery/ }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    const message = await screen.findByText("We could not connect this page. Try again.");
    expect(message.closest("[role='alert']")).not.toBeNull();
  });

  it("draws the pages as a ChoiceGroup: arrows move focus, Enter chooses", async () => {
    openPicker([
      { id: "p1", name: "Acme Bakery", has_instagram: false, instagram_username: null },
      { id: "p2", name: "Acme Cafe", has_instagram: true, instagram_username: "acmecafe" },
    ]);
    const group = await screen.findByRole("radiogroup", { name: "Facebook Page" });
    expect(group).toBeInTheDocument();
    const bakery = screen.getByRole("radio", { name: "Acme Bakery" });
    const cafe = screen.getByRole("radio", { name: "Acme Cafe" });
    expect(cafe).toHaveAccessibleDescription("Linked Instagram: @acmecafe");
    bakery.focus();
    fireEvent.keyDown(bakery, { key: "ArrowDown" });
    expect(cafe).toHaveFocus();
    expect(cafe).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("button", { name: "Confirm" })).toBeDisabled();
    fireEvent.keyDown(cafe, { key: "Enter" });
    expect(cafe).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("button", { name: "Confirm" })).toBeEnabled();
  });
});

describe("PlatformConnectionsClient from Post my media (batch 10)", () => {
  afterEach(() => {
    localStorage.removeItem("meta_beta");
  });

  it("links back to step 2 and keeps the return on the Meta and Threads sign-ins", async () => {
    localStorage.setItem("meta_beta", "1");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PlatformConnectionsClient clientId="client-1" returnTo="media" />
      </QueryClientProvider>
    );
    expect(screen.getByRole("link", { name: "Back to Post my media" })).toHaveAttribute(
      "href",
      "/campaigns/new/media?step=2&client=client-1"
    );
    expect(await screen.findByRole("link", { name: "Connect Threads" })).toHaveAttribute(
      "href",
      "/api/auth/threads?client_id=client-1&return_to=media"
    );
    for (const link of screen.getAllByRole("link", { name: "Connect Facebook and Instagram" })) {
      expect(link).toHaveAttribute("href", "/api/auth/meta?client_id=client-1&return_to=media");
    }
  });

  it("returns sign-ins to the Connections tab without a return, with no way back link", async () => {
    localStorage.setItem("meta_beta", "1");
    renderClient();
    expect(await screen.findByRole("link", { name: "Connect Threads" })).toHaveAttribute(
      "href",
      "/api/auth/threads?client_id=client-1&return_to=connections"
    );
    expect(screen.getByRole("link", { name: "Connect X" })).toHaveAttribute(
      "href",
      "/api/auth/x?client_id=client-1&return_to=connections"
    );
    expect(screen.queryByRole("link", { name: "Back to Post my media" })).toBeNull();
  });
});

describe("Meta page choice started from Post my media (batch 10)", () => {
  afterEach(() => {
    document.cookie = "meta_page_options=; max-age=0; path=/";
    window.history.pushState({}, "", "/");
  });

  it("goes back to step 2 with what was connected after the page is chosen", async () => {
    selectMetaPage.mockResolvedValue(undefined as never);
    const navigate = vi.fn();
    openPicker(undefined, { returnTo: "media", navigate });
    fireEvent.click(await screen.findByRole("radio", { name: /Acme Bakery/ }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith("/campaigns/new/media?step=2&client=client-1&connected=meta")
    );
  });

  it("stays on Connections without the media return", async () => {
    selectMetaPage.mockResolvedValue(undefined as never);
    const navigate = vi.fn();
    openPicker(undefined, { navigate });
    fireEvent.click(await screen.findByRole("radio", { name: /Acme Bakery/ }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(selectMetaPage).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(navigate).not.toHaveBeenCalled();
  });
});

describe("Connections started from a Campaign page (s32)", () => {
  afterEach(() => {
    document.cookie = "meta_page_options=; max-age=0; path=/";
    window.history.pushState({}, "", "/");
  });

  it("links back to the Campaign and carries its id on every sign-in", async () => {
    renderClient({ returnTo: "campaign", campaignId: CAMPAIGN });
    expect(screen.getByRole("link", { name: "Back to Campaign" })).toHaveAttribute("href", `/campaigns/${CAMPAIGN}`);
    expect(await screen.findByRole("link", { name: "Connect LinkedIn" })).toHaveAttribute(
      "href",
      `/api/auth/linkedin?client_id=client-1&return_to=campaign&campaign_id=${CAMPAIGN}`
    );
  });

  it("falls back to the Connections tab when the campaign id is not a UUID", async () => {
    renderClient({ returnTo: "campaign", campaignId: "../evil" });
    expect(screen.queryByRole("link", { name: "Back to Campaign" })).toBeNull();
    expect(await screen.findByRole("link", { name: "Connect X" })).toHaveAttribute(
      "href",
      "/api/auth/x?client_id=client-1&return_to=connections"
    );
  });

  it("goes back to the Campaign once the Facebook Page is chosen", async () => {
    selectMetaPage.mockResolvedValue(undefined as never);
    const navigate = vi.fn();
    openPicker(undefined, { returnTo: "campaign", campaignId: CAMPAIGN, navigate });
    fireEvent.click(await screen.findByRole("radio", { name: /Acme Bakery/ }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(`/campaigns/${CAMPAIGN}?connected=meta`));
  });
});

describe("OAuth values leave the URL after their toast (s32)", () => {
  let replaceState: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    useUIStore.setState({ toasts: [] });
    replaceState = vi.spyOn(window.history, "replaceState");
  });
  afterEach(() => {
    replaceState.mockRestore();
    window.history.pushState({}, "", "/");
  });

  it("toasts a success once and drops it from the URL with history, keeping other params", async () => {
    window.history.pushState({}, "", "/clients/client-1?tab=connections&success=linkedin");
    renderClient();
    await waitFor(() =>
      expect(useUIStore.getState().toasts.map((t) => t.message)).toContain("Connected to LinkedIn.")
    );
    expect(window.location.pathname + window.location.search).toBe("/clients/client-1?tab=connections");
    expect(replaceState).toHaveBeenCalledTimes(1);
  });

  it("clears an error the same way", async () => {
    window.history.pushState({}, "", "/clients/client-1/connections?error=Nope.&return_to=media");
    renderClient({ returnTo: "media" });
    await waitFor(() => expect(useUIStore.getState().toasts.map((t) => t.message)).toContain("Nope."));
    expect(window.location.search).toBe("?return_to=media");
  });

  it("shows no toast and leaves the URL alone when there is nothing to report (a reload)", async () => {
    window.history.pushState({}, "", "/clients/client-1?tab=connections");
    renderClient();
    await screen.findByRole("link", { name: "Connect X" });
    expect(useUIStore.getState().toasts).toHaveLength(0);
    expect(replaceState).not.toHaveBeenCalled();
  });
});

describe("Embedded in the Client page tab (s32)", () => {
  it("hides its own page heading", async () => {
    renderClient({ embedded: true });
    await screen.findByRole("link", { name: "Connect X" });
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });

  it("keeps the heading on the Connections page", async () => {
    renderClient();
    expect(screen.getByRole("heading", { level: 1, name: "Connections" })).toBeInTheDocument();
  });
});

describe("Connection cards (s32)", () => {
  afterEach(() => {
    localStorage.removeItem("meta_beta");
    listConnections.mockReset();
    listConnections.mockImplementation(async () => ({ items: [], linkedin_org_posting_enabled: false }));
  });

  it("draws Instagram, Facebook and Threads as three cards", async () => {
    localStorage.setItem("meta_beta", "1");
    renderClient();
    await screen.findByRole("link", { name: "Connect Threads" });
    for (const name of ["Instagram", "Facebook", "Threads"]) {
      expect(screen.getByRole("article", { name })).toBeInTheDocument();
    }
    expect(screen.getAllByRole("link", { name: "Connect Facebook and Instagram" })).toHaveLength(2);
  });

  it("keeps the Meta beta lock: no sign-in until unlocked", async () => {
    renderClient();
    const unlock = await screen.findByRole("button", { name: "I'm a beta tester" });
    expect(screen.queryByRole("link", { name: "Connect Threads" })).toBeNull();
    fireEvent.click(unlock);
    expect(await screen.findByRole("link", { name: "Connect Threads" })).toBeInTheDocument();
    expect(localStorage.getItem("meta_beta")).toBe("1");
  });

  it("shows a broken connection as Reconnect needed", async () => {
    listConnections.mockImplementation(async () => ({
      items: [
        {
          platform: "linkedin",
          connected: true,
          account_identifier: "Alice",
          health: "reconnect_needed",
          reconnect_reason: "expired",
          token_expires_at: "2026-12-01T00:00:00Z",
          missing_permissions: [],
        },
      ],
      linkedin_org_posting_enabled: false,
    }) as PlatformConnectionsResponse);
    renderClient();
    const card = await screen.findByRole("article", { name: "LinkedIn, Alice" });
    expect(card).toHaveTextContent("Reconnect needed");
    expect(card).toHaveTextContent("Posting to a Company Page is not available yet.");
    expect(screen.getByRole("link", { name: "Reconnect LinkedIn" })).toHaveAttribute(
      "href",
      "/api/auth/linkedin?client_id=client-1&return_to=connections"
    );
  });
});
