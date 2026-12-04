/** The /clients server page: an `error` value shows the fixed notice and stops the redirect. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import ClientsPage from "@/app/(app)/clients/page";
import { useClientStore } from "@/lib/stores/useClientStore";

const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), refresh: vi.fn() }),
}));

beforeEach(() => {
  replace.mockClear();
  useClientStore.setState({ activeClientId: "client-a", isInitialized: true });
});

describe("ClientsPage", () => {
  it("shows the notice and does not redirect when the URL carries an error", async () => {
    render(await ClientsPage({ searchParams: Promise.resolve({ error: "connection_not_finished" }) }));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("The connection did not finish");
    expect(screen.getByRole("alert")).toHaveAccessibleName("The connection did not finish");
    expect(replace).not.toHaveBeenCalled();
  });

  it("never shows the error value itself", async () => {
    render(await ClientsPage({ searchParams: Promise.resolve({ error: "Injected words" }) }));
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toContain("Injected");
  });

  it("redirects as before without an error", async () => {
    render(await ClientsPage({ searchParams: Promise.resolve({}) }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/clients/client-a");
  });
});
