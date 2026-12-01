import { describe, it, expect, vi, beforeEach } from "vitest";
import { act, render, screen, within } from "@testing-library/react";

let mockPathname = "/clients/c1/clips";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/layout/ClientSwitcher", () => ({ ClientSwitcher: () => null }));

import { Sidebar } from "@/components/layout/sidebar";
import { MobileDrawer } from "@/components/layout/MobileDrawer";
import { isNavActive } from "@/components/layout/NavItem";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useUIStore } from "@/lib/stores/useUIStore";

describe("Clips navigation entry (Story 31.12)", () => {
  beforeEach(() => {
    mockPathname = "/clients/c1/clips";
    act(() => {
      useClientStore.setState({ activeClientId: "c1" });
      useUIStore.setState({ isMobileDrawerOpen: true });
    });
  });

  it("shows Clips for the active Client in the sidebar, current on the library and a recording", () => {
    const { rerender } = render(<Sidebar />);
    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const clips = within(nav).getByRole("link", { name: /Clips/ });
    expect(clips.getAttribute("href")).toBe("/clients/c1/clips");
    expect(clips.getAttribute("aria-current")).toBe("page");
    expect(clips.className).toContain("min-h-[44px]");
    expect(clips.querySelector("svg")).toBeTruthy();
    // The Clients entry is not also marked current inside the Client's Clips area.
    expect(within(nav).getByRole("link", { name: /Clients/ }).getAttribute("aria-current")).toBeNull();
    mockPathname = "/clients/c1/clips/r1";
    rerender(<Sidebar />);
    expect(within(nav).getByRole("link", { name: /Clips/ }).getAttribute("aria-current")).toBe("page");
    mockPathname = "/clients/c1";
    rerender(<Sidebar />);
    expect(within(nav).getByRole("link", { name: /Clips/ }).getAttribute("aria-current")).toBeNull();
    expect(within(nav).getByRole("link", { name: /Clients/ }).getAttribute("aria-current")).toBe("page");
  });

  it("shows Clips in the mobile drawer", () => {
    render(<MobileDrawer />);
    const drawer = document.getElementById("mobile-nav-drawer") as HTMLElement;
    const clips = within(drawer).getByRole("link", { name: "Clips" });
    expect(clips.getAttribute("href")).toBe("/clients/c1/clips");
    expect(clips.getAttribute("aria-current")).toBe("page");
  });

  it("hides Clips without an active Client", () => {
    act(() => useClientStore.setState({ activeClientId: null }));
    render(<Sidebar />);
    expect(screen.queryByRole("link", { name: /Clips/ })).toBeNull();
  });

  it("matches sub-paths and honours exclusions", () => {
    expect(isNavActive("/clients/c1/clips", "/clients/c1")).toBe(true);
    expect(isNavActive("/clients/c1/clips", "/clients/c1", ["/clients/c1/clips"])).toBe(false);
    expect(isNavActive("/clients/c1/clipsX", "/clients/c1/clips")).toBe(false);
  });
});
