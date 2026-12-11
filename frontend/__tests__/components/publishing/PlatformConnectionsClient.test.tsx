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
vi.mock("@/components/publishing/PlatformConnectionCard", () => ({
  PlatformConnectionCard: () => null,
  PlatformConnectionCardSkeleton: () => null,
}));
vi.mock("@/components/publishing/DeliveryTokensCard", () => ({ DeliveryTokensCard: () => null }));

import { PlatformConnectionsClient } from "@/components/publishing/PlatformConnectionsClient";
import { APIError, publishingApi } from "@/lib/api";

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
    expect(screen.getByRole("link", { name: "Connect Facebook and Instagram" })).toHaveAttribute(
      "href",
      "/api/auth/meta?client_id=client-1&return_to=media"
    );
  });

  it("has no way back without the return", async () => {
    localStorage.setItem("meta_beta", "1");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PlatformConnectionsClient clientId="client-1" />
      </QueryClientProvider>
    );
    expect(await screen.findByRole("link", { name: "Connect Threads" })).toHaveAttribute(
      "href",
      "/api/auth/threads?client_id=client-1"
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
