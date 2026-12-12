/** The Client page's three kit tabs, following `?tab=`. */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ClientDetailTabs, clientTabHref, parseClientTab } from "@/components/clients/ClientDetailTabs";

let mockParams = new URLSearchParams();
vi.mock("next/navigation", () => ({
  useSearchParams: () => mockParams,
}));

function renderTabs() {
  return render(
    <ClientDetailTabs
      profileContent={<p>Profile panel</p>}
      voiceContent={<p>Voice panel</p>}
      connectionsContent={<p>Connections panel</p>}
    />,
  );
}

function panel(text: string) {
  return screen.getByText(text).closest('[role="tabpanel"]') as HTMLElement;
}

describe("ClientDetailTabs", () => {
  beforeEach(() => {
    mockParams = new URLSearchParams();
    window.history.replaceState(null, "", "/clients/c1");
  });

  it("shows Profile, Brand voice and Connections, Profile selected by default", () => {
    renderTabs();
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Profile", "Brand voice", "Connections"]);
    expect(screen.getByRole("tab", { name: "Profile" })).toHaveAttribute("aria-selected", "true");
    expect(panel("Profile panel")).not.toHaveAttribute("hidden");
    expect(panel("Voice panel")).toHaveAttribute("hidden");
    expect(panel("Connections panel")).toHaveAttribute("hidden");
  });

  it.each([
    ["voice", "Brand voice", "Voice panel"],
    ["connections", "Connections", "Connections panel"],
  ])("opens on ?tab=%s", (tab, label, text) => {
    mockParams = new URLSearchParams({ tab });
    renderTabs();
    expect(screen.getByRole("tab", { name: label })).toHaveAttribute("aria-selected", "true");
    expect(panel(text)).not.toHaveAttribute("hidden");
    expect(panel("Profile panel")).toHaveAttribute("hidden");
  });

  it("falls back to Profile for an unknown tab", () => {
    mockParams = new URLSearchParams({ tab: "settings" });
    renderTabs();
    expect(screen.getByRole("tab", { name: "Profile" })).toHaveAttribute("aria-selected", "true");
  });

  it("moves with arrow keys, Home and End, and writes the tab into the address keeping other params", () => {
    window.history.replaceState(null, "", "/clients/c1?success=linkedin");
    renderTabs();
    const profile = screen.getByRole("tab", { name: "Profile" });
    profile.focus();
    fireEvent.keyDown(profile, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Brand voice" })).toHaveFocus();
    expect(screen.getByRole("tab", { name: "Brand voice" })).toHaveAttribute("aria-selected", "true");
    expect(new URL(window.location.href).searchParams.get("tab")).toBe("voice");
    expect(new URL(window.location.href).searchParams.get("success")).toBe("linkedin");

    fireEvent.keyDown(screen.getByRole("tab", { name: "Brand voice" }), { key: "End" });
    expect(screen.getByRole("tab", { name: "Connections" })).toHaveAttribute("aria-selected", "true");
    expect(new URL(window.location.href).searchParams.get("tab")).toBe("connections");

    fireEvent.keyDown(screen.getByRole("tab", { name: "Connections" }), { key: "Home" });
    expect(profile).toHaveAttribute("aria-selected", "true");
    expect(new URL(window.location.href).searchParams.has("tab")).toBe(false);
  });

  it("follows a navigation that changes ?tab=", () => {
    const { rerender } = renderTabs();
    mockParams = new URLSearchParams({ tab: "connections" });
    rerender(
      <ClientDetailTabs
        profileContent={<p>Profile panel</p>}
        voiceContent={<p>Voice panel</p>}
        connectionsContent={<p>Connections panel</p>}
      />,
    );
    expect(screen.getByRole("tab", { name: "Connections" })).toHaveAttribute("aria-selected", "true");
  });

  it("keeps hidden panels mounted", () => {
    renderTabs();
    fireEvent.click(screen.getByRole("tab", { name: "Connections" }));
    expect(screen.getByText("Profile panel")).toBeInTheDocument();
  });

  it("parses and builds tab links", () => {
    expect(parseClientTab("voice")).toBe("voice");
    expect(parseClientTab(null)).toBe("profile");
    expect(clientTabHref("c1", "connections")).toBe("/clients/c1?tab=connections");
    expect(clientTabHref("c1", "profile")).toBe("/clients/c1");
  });
});
