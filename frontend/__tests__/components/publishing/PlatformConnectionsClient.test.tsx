import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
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
) {
  const options = { clientId: "client-1", pages };
  document.cookie = `meta_page_options=${encodeURIComponent(JSON.stringify(options))}; path=/`;
  window.history.pushState({}, "", "/clients/client-1/connections?meta_picker=1");
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PlatformConnectionsClient clientId="client-1" />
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
