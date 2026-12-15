import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

let mockPathname = "/dashboard";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

// The real switcher portals its mobile sheet to <body>; the mock mirrors that.
let mockClientSheetOpen = false;
vi.mock("@/components/layout/ClientSwitcher", async () => {
  const { createPortal } = await import("react-dom");
  return {
    ClientSwitcher: () =>
      mockClientSheetOpen
        ? createPortal(<div role="dialog" data-client-sheet="open" />, document.body)
        : null,
  };
});
vi.mock("@/components/layout/sidebar", () => ({
  Sidebar: () => null,
}));
vi.mock("@/components/layout/TrialNudgeToast", () => ({
  TrialNudgeToast: () => null,
}));
vi.mock("@/components/common/UpgradePromptModal", () => ({
  UpgradePromptModal: () => null,
}));
vi.mock("@/lib/api", () => ({
  clientsApi: {
    list: vi.fn().mockResolvedValue({
      clients: [],
      plan_at_limit: false,
      plan_tier: "free",
      client_limit: 1,
    }),
  },
  subscriptionsApi: {
    getStatus: vi.fn().mockResolvedValue({ status: "active" }),
    getMe: vi.fn().mockResolvedValue({ status: "active" }),
  },
}));

import { MobileTopBar } from "@/components/layout/MobileTopBar";
import { MobileDrawer, FOCUSABLE_SELECTOR } from "@/components/layout/MobileDrawer";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/Button";
import { useUIStore } from "@/lib/stores/useUIStore";
import { useClientStore } from "@/lib/stores/useClientStore";
import { subscriptionsApi } from "@/lib/api";

function renderNav() {
  return render(
    <>
      <MobileTopBar />
      <MobileDrawer />
    </>
  );
}

/** The drawer's nav links, without the brand link home at the top. */
const NAV_LINKS = 'a:not([aria-label="PersonPress home"])';

function getDrawer() {
  return document.getElementById("mobile-nav-drawer") as HTMLElement;
}

function getTrigger() {
  return document.getElementById("mobile-nav-trigger") as HTMLButtonElement;
}

function openDrawer() {
  fireEvent.click(getTrigger());
}

describe("Mobile navigation (Story 22.1)", () => {
  beforeEach(() => {
    mockPathname = "/dashboard";
    mockClientSheetOpen = false;
    document.body.style.overflow = "";
    act(() => {
      useUIStore.setState({ isMobileDrawerOpen: false, isCreateDialogOpen: false });
      useClientStore.setState({ activeClientId: null });
    });
  });

  describe("MobileTopBar", () => {
    it("renders the hamburger first (top-left) with a 44px touch target and md:hidden", () => {
      renderNav();
      const trigger = getTrigger();
      expect(trigger).toHaveAccessibleName("Open navigation");
      expect(trigger.className).toContain("min-h-[44px]");
      expect(trigger.className).toContain("min-w-[44px]");

      const header = trigger.closest("header") as HTMLElement;
      expect(header.className).toContain("md:hidden");
      expect(header.className).not.toContain("lg:hidden");
      expect(header.firstElementChild).toBe(trigger);
    });

    it("has a 44px Create icon button beside the hamburger that opens the Create dialog", () => {
      renderNav();
      const create = screen.getByRole("button", { name: "Create" });
      expect(getTrigger().nextElementSibling).toBe(create);
      expect(create.className).toContain("size-11");
      fireEvent.click(create);
      expect(useUIStore.getState().isCreateDialogOpen).toBe(true);
    });
  });

  describe("MobileDrawer", () => {
    it("leads with the brand, a link home that closes the drawer", () => {
      renderNav();
      openDrawer();
      const home = getDrawer().querySelector('a[aria-label="PersonPress home"]') as HTMLAnchorElement;
      expect(home).toHaveAttribute("href", "/dashboard");
      fireEvent.click(home);
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(false);
    });

    it("is a full-screen white overlay with paper styling and md:hidden", () => {
      renderNav();
      const drawer = getDrawer();
      expect(drawer).toHaveAttribute("role", "dialog");
      for (const cls of [
        "md:hidden",
        "fixed",
        "inset-0",
        "right-14",
        "z-50",
        "bg-white",
        "border-r-0",
        "rounded-none",
        "transition-transform",
        "duration-300",
        "motion-reduce:transition-none",
      ]) {
        expect(drawer.className).toContain(cls);
      }
      expect(drawer.className).not.toContain("w-[280px]");
    });

    it("is inert, aria-hidden and translated out when closed", () => {
      renderNav();
      const drawer = getDrawer();
      expect(drawer).toHaveAttribute("inert");
      expect(drawer).toHaveAttribute("aria-hidden", "true");
      expect(drawer.className).toContain("-translate-x-full");
    });

    it("opens on hamburger tap, moves focus to the close button and locks body scroll", () => {
      renderNav();
      openDrawer();
      const drawer = getDrawer();
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(true);
      expect(drawer).not.toHaveAttribute("inert");
      expect(drawer).not.toHaveAttribute("aria-hidden");
      expect(drawer.className).toContain("translate-x-0");
      expect(screen.getByRole("button", { name: "Close navigation" })).toHaveFocus();
      expect(document.body.style.overflow).toBe("hidden");
      expect(getTrigger()).toHaveAttribute("aria-expanded", "true");
    });

    it("closes via the X button and returns focus to the hamburger", () => {
      renderNav();
      openDrawer();
      fireEvent.click(screen.getByRole("button", { name: "Close navigation" }));
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(false);
      expect(getDrawer().className).toContain("-translate-x-full");
      expect(getTrigger()).toHaveFocus();
      expect(document.body.style.overflow).toBe("");
    });

    it("closes via the backdrop", () => {
      renderNav();
      openDrawer();
      const backdrop = screen.getByTestId("mobile-drawer-backdrop");
      expect(backdrop.className).toContain("fixed");
      expect(backdrop.className).toContain("inset-0");
      expect(backdrop.className).toContain("z-40");
      expect(backdrop.className).toContain("bg-ink/40");
      fireEvent.click(backdrop);
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(false);
      expect(getTrigger()).toHaveFocus();
    });

    it("closes on Escape", () => {
      renderNav();
      openDrawer();
      fireEvent.keyDown(document, { key: "Escape" });
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(false);
      expect(getTrigger()).toHaveFocus();
    });

    it("closes when a nav link is tapped", () => {
      renderNav();
      openDrawer();
      const drawer = getDrawer();
      const link = Array.from(drawer.querySelectorAll("a")).find(
        (a) => a.textContent === "Calendar"
      ) as HTMLAnchorElement;
      fireEvent.click(link);
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(false);
      // Navigation closes leave focus for the new page, not the hamburger.
      expect(getTrigger()).not.toHaveFocus();
    });

    it("lets an open client sheet consume Escape (drawer stays open)", () => {
      mockClientSheetOpen = true;
      renderNav();
      openDrawer();
      fireEvent.keyDown(document, { key: "Escape" });
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(true);
    });

    it("does not trap Tab while the client sheet is open", () => {
      mockClientSheetOpen = true;
      renderNav();
      openDrawer();
      const focusable = Array.from(
        getDrawer().querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      );
      const last = focusable[focusable.length - 1];
      last.focus();
      expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(true);
      expect(last).toHaveFocus();
    });

    it("restores the previous body overflow value on close", () => {
      document.body.style.overflow = "clip";
      renderNav();
      openDrawer();
      expect(document.body.style.overflow).toBe("hidden");
      fireEvent.click(screen.getByRole("button", { name: "Close navigation" }));
      expect(document.body.style.overflow).toBe("clip");
    });

    it("closes when the viewport grows past md", () => {
      const listeners: Array<(e: { matches: boolean }) => void> = [];
      const original = window.matchMedia;
      window.matchMedia = vi.fn().mockReturnValue({
        matches: false,
        addEventListener: (_: string, cb: (e: { matches: boolean }) => void) => listeners.push(cb),
        removeEventListener: vi.fn(),
      }) as unknown as typeof window.matchMedia;
      try {
        renderNav();
        openDrawer();
        expect(useUIStore.getState().isMobileDrawerOpen).toBe(true);
        act(() => listeners.forEach((cb) => cb({ matches: true })));
        expect(useUIStore.getState().isMobileDrawerOpen).toBe(false);
        expect(document.body.style.overflow).toBe("");
      } finally {
        window.matchMedia = original;
      }
    });

    it("cycles Tab focus from the last to the first element and back with Shift+Tab", () => {
      renderNav();
      openDrawer();
      const drawer = getDrawer();
      const focusable = Array.from(
        drawer.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      );
      const first = focusable[0];
      const last = focusable[focusable.length - 1];

      last.focus();
      fireEvent.keyDown(document, { key: "Tab" });
      expect(first).toHaveFocus();

      first.focus();
      fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
      expect(last).toHaveFocus();
    });

    it("does not intercept Tab from a middle element", () => {
      renderNav();
      openDrawer();
      const focusable = Array.from(
        getDrawer().querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      );
      const middle = focusable[1];
      middle.focus();
      expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(true);
      expect(middle).toHaveFocus();
      expect(fireEvent.keyDown(document, { key: "Tab", shiftKey: true })).toBe(true);
      expect(middle).toHaveFocus();
    });

    it("pulls focus back into the drawer when Tab fires from outside it", () => {
      renderNav();
      openDrawer();
      (document.activeElement as HTMLElement).blur();
      fireEvent.keyDown(document, { key: "Tab" });
      expect(getDrawer().contains(document.activeElement)).toBe(true);
    });

    it("uses sans nav labels, no section headings and 44px links", () => {
      renderNav();
      const drawer = getDrawer();
      expect(drawer.querySelectorAll("h2")).toHaveLength(0);
      const links = Array.from(drawer.querySelectorAll(NAV_LINKS));
      expect(links.length).toBeGreaterThan(0);
      links.forEach((link) => {
        expect(link.className).toContain("min-h-[44px]");
        expect(link.querySelector("span")?.className).toContain("font-body");
        expect(link.querySelector("span")?.className).not.toContain("font-mono");
      });
    });

    it("lists the sidebar items in the same order", () => {
      act(() => useClientStore.setState({ activeClientId: "c1", clients: [{ id: "c1", name: "Acme" }] as never }));
      renderNav();
      const labels = Array.from(getDrawer().querySelectorAll(NAV_LINKS)).map((a) => a.textContent);
      expect(labels).toEqual([
        "Dashboard",
        "Content",
        "Calendar",
        "Clips",
        "Blog",
        "Plan My Week",
        "Analytics",
        "Client",
        "Help",
        "Account",
      ]);
      expect(getDrawer().textContent).toContain("Acme");
    });

    it("Create closes the drawer first, then opens the Create dialog", () => {
      renderNav();
      openDrawer();
      const create = Array.from(getDrawer().querySelectorAll("button")).find(
        (b) => b.textContent === "Create"
      ) as HTMLButtonElement;
      const order: string[] = [];
      const unsubscribe = useUIStore.subscribe((s, prev) => {
        if (prev.isMobileDrawerOpen && !s.isMobileDrawerOpen) order.push("drawer closed");
        if (!prev.isCreateDialogOpen && s.isCreateDialogOpen) order.push("dialog opened");
      });
      fireEvent.click(create);
      unsubscribe();
      expect(order).toEqual(["drawer closed", "dialog opened"]);
      // Focus waits on the hamburger, where the dialog returns it on close.
      expect(getTrigger()).toHaveFocus();
    });

    it("contains no emojis or em-dashes in its copy", () => {
      renderNav();
      const text = getDrawer().textContent ?? "";
      expect(text).not.toMatch(/—|--/);
      expect(text).not.toMatch(/\p{Extended_Pictographic}/u);
    });
  });

  describe("AppShell", () => {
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

    it("mounts the Create dialog: the top-bar Create opens it", async () => {
      renderShell();
      fireEvent.click(screen.getByRole("button", { name: "Create" }));
      expect(await screen.findByRole("dialog", { name: "Create" })).toBeInTheDocument();
    });

    it("removes the top padding from md up", () => {
      renderShell();
      const main = screen.getByRole("main");
      expect(main.className).toContain("pt-14");
      expect(main.className).toContain("md:pt-0");
      expect(main.className).not.toContain("lg:pt-0");
    });

    it("renders the upgrade banner inside main, above the page content", async () => {
      vi.mocked(subscriptionsApi.getMe).mockResolvedValueOnce({
        status: "trial_expired",
      } as Awaited<ReturnType<typeof subscriptionsApi.getMe>>);
      renderShell();
      const banner = await screen.findByRole("region", { name: "Plan" });
      expect(banner).toHaveTextContent("Your trial has ended.");
      expect(banner).not.toHaveAttribute("role", "status");
      const main = screen.getByRole("main");
      expect(main).toContainElement(banner);
      const content = screen.getByText("content");
      expect(banner.compareDocumentPosition(content) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("refetches a cached plan when the status check sees a payment due, then shows the banner", async () => {
      vi.mocked(subscriptionsApi.getStatus).mockResolvedValueOnce({
        status: "past_due",
      } as Awaited<ReturnType<typeof subscriptionsApi.getStatus>>);
      vi.mocked(subscriptionsApi.getMe).mockResolvedValueOnce({
        status: "past_due",
      } as Awaited<ReturnType<typeof subscriptionsApi.getMe>>);
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      // A fresh cached copy from before the payment failed: no fetch on mount.
      qc.setQueryData(["subscription"], { status: "active" });
      render(
        <QueryClientProvider client={qc}>
          <AppShell>
            <p>content</p>
          </AppShell>
        </QueryClientProvider>
      );
      const text = await screen.findByText(
        "Your last payment did not go through. Update your payment details to keep creating and publishing."
      );
      const banner = text.closest("section[aria-label='Plan']") as HTMLElement;
      expect(banner).not.toBeNull();
      expect(banner.querySelector("a[href='/account#billing']")).toHaveTextContent("Update payment");
    });

    it("renders the drawer after main so its backdrop paints above page-level z-40 bars", () => {
      renderShell();
      const main = screen.getByRole("main");
      const backdrop = screen.getByTestId("mobile-drawer-backdrop");
      expect(main.compareDocumentPosition(backdrop) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it("makes main content inert while the drawer is open", () => {
      renderShell();
      const main = screen.getByRole("main");
      expect(main).not.toHaveAttribute("inert");
      act(() => useUIStore.getState().openMobileDrawer());
      expect(main).toHaveAttribute("inert");
    });

    it("closes the drawer when the route changes", () => {
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const view = render(
        <QueryClientProvider client={qc}>
          <AppShell>
            <p>content</p>
          </AppShell>
        </QueryClientProvider>
      );
      act(() => useUIStore.getState().openMobileDrawer());
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(true);

      mockPathname = "/calendar";
      view.rerender(
        <QueryClientProvider client={qc}>
          <AppShell>
            <p>content</p>
          </AppShell>
        </QueryClientProvider>
      );
      expect(useUIStore.getState().isMobileDrawerOpen).toBe(false);
    });
  });

  describe("Global touch targets", () => {
    it("shared Button carries a mobile-only 44px floor", () => {
      render(<Button>Save</Button>);
      expect(screen.getByRole("button", { name: "Save" }).className).toContain(
        "max-md:min-h-[44px]"
      );
    });
  });
});
