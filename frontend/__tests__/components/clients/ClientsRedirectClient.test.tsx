/** /clients redirects, except after a connection whose state check failed. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { ClientsRedirectClient } from "@/components/clients/ClientsRedirectClient";
import { useClientStore } from "@/lib/stores/useClientStore";

const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn(), refresh: vi.fn() }),
}));

const BANNED = /[—–]|--|please|successfully/i;

describe("ClientsRedirectClient", () => {
  beforeEach(() => {
    replace.mockClear();
    useClientStore.setState({ activeClientId: "client-a", isInitialized: true });
  });

  it("redirects to the active client without an error", () => {
    const { container } = render(<ClientsRedirectClient />);
    expect(replace).toHaveBeenCalledWith("/clients/client-a");
    expect(container).toBeEmptyDOMElement();
  });

  it("redirects to the dashboard without an active client", () => {
    useClientStore.setState({ activeClientId: null });
    render(<ClientsRedirectClient />);
    expect(replace).toHaveBeenCalledWith("/dashboard");
  });

  it("stays and shows the fixed notice with a link to the active client's connections", () => {
    render(<ClientsRedirectClient connectionError />);
    expect(replace).not.toHaveBeenCalled();
    const alert = screen.getByRole("alert");
    expect(screen.getByRole("heading", { name: "The connection did not finish" })).toBeInTheDocument();
    expect(alert).toHaveTextContent(
      "PersonnaPress could not tell which client this sign-in was for, so nothing was connected. This can happen when the sign-in takes too long or is finished in another tab. Open the client's connections and connect again.",
    );
    expect(alert.textContent ?? "").not.toMatch(BANNED);
    expect(screen.getByRole("link", { name: "Open connections" })).toHaveAttribute(
      "href",
      "/clients/client-a/connections",
    );
  });

  it("puts the page H1 above the alert card and names the tab after it", () => {
    document.title = "Clients | PersonnaPress";
    const { unmount } = render(<ClientsRedirectClient connectionError />);
    const h1 = screen.getByRole("heading", { level: 1, name: "The connection did not finish" });
    const alert = screen.getByRole("alert");
    expect(alert.contains(h1)).toBe(false);
    expect(h1.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(alert).toHaveAccessibleName("The connection did not finish");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(document.title).toBe("The connection did not finish | PersonnaPress");
    unmount();
    expect(document.title).toBe("Clients | PersonnaPress");
  });

  it("offers the dashboard when there is no active client", () => {
    useClientStore.setState({ activeClientId: null });
    render(<ClientsRedirectClient connectionError />);
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "Go to dashboard" })).toHaveAttribute("href", "/dashboard");
  });

  it("shows no action until the client list is initialized, then the right one", () => {
    useClientStore.setState({ isInitialized: false });
    render(<ClientsRedirectClient connectionError />);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    act(() => useClientStore.setState({ isInitialized: true }));
    expect(screen.getByRole("link", { name: "Open connections" })).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });
});
