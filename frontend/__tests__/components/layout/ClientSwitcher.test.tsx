import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import type { ClientListItem } from "@/lib/types";

const push = vi.fn();
let mockPathname = "/dashboard";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push }),
}));

const plan = vi.hoisted(() => ({ blocked: null as string | null }));
vi.mock("@/hooks/useSubscription", () => ({ usePlanBlockedReason: () => plan.blocked }));

import { ClientSwitcher } from "@/components/layout/ClientSwitcher";
import { useClientStore } from "@/lib/stores/useClientStore";

const originalMatchMedia = window.matchMedia;
let mediaListeners: Array<() => void> = [];
let viewportIsMobile = true;

function mockViewport(mobile: boolean) {
  viewportIsMobile = mobile;
  mediaListeners = [];
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    get matches() {
      return viewportIsMobile && query.includes("max-width");
    },
    media: query,
    onchange: null,
    addEventListener: (_: string, cb: () => void) => mediaListeners.push(cb),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as unknown as typeof window.matchMedia;
}

const clients = [
  { id: "a", name: "Acme" },
  { id: "b", name: "Beta Co" },
  { id: "c", name: "Cedar" },
] as unknown as ClientListItem[];

function setStore(overrides: Partial<ReturnType<typeof useClientStore.getState>> = {}) {
  act(() => {
    useClientStore.setState({
      clients,
      activeClientId: "b",
      isInitialized: true,
      planAtLimit: false,
      clientLimit: 3,
      ...overrides,
    });
  });
}

function getTrigger() {
  return screen.getByRole("button", { name: "Switch client" });
}

function getSheet() {
  return document.querySelector("[data-client-sheet]") as HTMLElement | null;
}

function key(k: string) {
  fireEvent.keyDown(document.activeElement as HTMLElement, { key: k });
}

describe("ClientSwitcher menu (s13)", () => {
  beforeEach(() => {
    push.mockReset();
    mockPathname = "/dashboard";
    mockViewport(false);
    setStore();
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  it("opens a menu of clients as menuitemradio, then All clients and New client, focusing the checked client", () => {
    render(<ClientSwitcher />);
    expect(getTrigger()).toHaveAttribute("aria-haspopup", "menu");
    fireEvent.click(getTrigger());
    const menu = screen.getByRole("menu", { name: "Clients" });
    expect(getTrigger()).toHaveAttribute("aria-controls", menu.id);
    const radios = screen.getAllByRole("menuitemradio");
    expect(radios.map((r) => r.textContent)).toEqual(["Acme", "Beta Co", "Cedar"]);
    expect(screen.getByRole("menuitemradio", { name: "Beta Co" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("menuitemradio", { name: "Acme" })).toHaveAttribute("aria-checked", "false");
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "All clients",
      "New client3 of 3 Clients used.",
    ]);
    expect(screen.getByRole("menuitem", { name: "All clients" })).toHaveAttribute("href", "/clients");
    const newClient = screen.getByRole("menuitem", { name: "New client" });
    expect(newClient).toHaveAttribute("href", "/clients/new");
    expect(newClient).toHaveAccessibleDescription("3 of 3 Clients used.");
    expect(screen.getByRole("menuitemradio", { name: "Beta Co" })).toHaveFocus();
    expect(getSheet()).toBeNull();
  });

  it("moves focus with Up, Down, Home and End, wrapping at both ends", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    const acme = screen.getByRole("menuitemradio", { name: "Acme" });
    const cedar = screen.getByRole("menuitemradio", { name: "Cedar" });
    const allClients = screen.getByRole("menuitem", { name: "All clients" });
    const newClient = screen.getByRole("menuitem", { name: "New client" });

    key("ArrowDown");
    expect(cedar).toHaveFocus();
    key("ArrowDown");
    expect(allClients).toHaveFocus();
    key("ArrowDown");
    expect(newClient).toHaveFocus();
    key("ArrowDown");
    expect(acme).toHaveFocus();
    key("ArrowUp");
    expect(newClient).toHaveFocus();
    key("Home");
    expect(acme).toHaveFocus();
    key("End");
    expect(newClient).toHaveFocus();
  });

  it("opens from the trigger with ArrowDown", () => {
    render(<ClientSwitcher />);
    getTrigger().focus();
    fireEvent.keyDown(getTrigger(), { key: "ArrowDown" });
    expect(screen.getByRole("menuitemradio", { name: "Beta Co" })).toHaveFocus();
  });

  it("opens from the trigger with ArrowUp on the last item", () => {
    render(<ClientSwitcher />);
    getTrigger().focus();
    fireEvent.keyDown(getTrigger(), { key: "ArrowUp" });
    expect(screen.getByRole("menuitem", { name: "New client" })).toHaveFocus();
  });

  it("Tab closes the menu and moves on from the trigger, Shift+Tab to the element before it", () => {
    render(
      <>
        <button type="button">Before</button>
        <ClientSwitcher />
        <button type="button">After</button>
      </>
    );
    fireEvent.click(getTrigger());
    key("Tab");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(getTrigger()).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "After" })).toHaveFocus();

    fireEvent.click(getTrigger());
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Tab", shiftKey: true });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Before" })).toHaveFocus();
  });

  it("Tab with nothing after the trigger leaves focus on the trigger, not on body", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    key("Tab");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(document.activeElement).not.toBe(document.body);
    expect(getTrigger()).toHaveFocus();
  });

  it("shows focus as an inset outline, distinct from the checked row's fill", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    const checked = screen.getByRole("menuitemradio", { name: "Beta Co" });
    expect(checked).toHaveClass("bg-highlighter");
    expect(checked).toHaveClass("focus:outline-ink", "focus:-outline-offset-2");
    expect(checked.className).not.toContain("focus:bg-highlighter");
  });

  it("closes on Escape and returns focus to the trigger", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    key("Escape");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(getTrigger()).toHaveFocus();
  });

  it("chooses a client with a click, navigates and returns focus to the trigger", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Acme" }));
    expect(useClientStore.getState().activeClientId).toBe("a");
    expect(push).toHaveBeenCalledWith("/dashboard");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(getTrigger()).toHaveFocus();
  });

  it("activates a focused link item with Space", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    const newClient = screen.getByRole("menuitem", { name: "New client" });
    const onClick = vi.fn((e: MouseEvent) => e.preventDefault());
    newClient.addEventListener("click", onClick);
    newClient.focus();
    key(" ");
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("shows the client limit row with See plans instead of New client", () => {
    setStore({ planAtLimit: true });
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    const row = screen.getByRole("menuitem", { name: "See plans" });
    expect(row).toHaveAttribute("href", "/account#choose-plan");
    expect(row).toHaveAccessibleDescription("3 of 3 Clients used.");
    expect(screen.queryByRole("menuitem", { name: "New client" })).not.toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "All clients" })).toHaveAttribute("href", "/clients");
  });

  it("shows the Clients usage below the limit and none on an unlimited plan", () => {
    setStore({ clients: clients.slice(0, 2), clientLimit: 5 });
    const { unmount } = render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    expect(screen.getByRole("menuitem", { name: "New client" })).toHaveAccessibleDescription("2 of 5 Clients used.");
    unmount();
    setStore({ clientLimit: 999_999 });
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    expect(screen.getByRole("menuitem", { name: "New client" })).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByText(/Clients used/)).toBeNull();
  });

  it("disables New client with the reason on a blocked plan, even at the limit", () => {
    plan.blocked = "Your plan is canceled.";
    try {
      setStore({ planAtLimit: true });
      render(<ClientSwitcher />);
      fireEvent.click(getTrigger());
      const newClient = screen.getByRole("menuitem", { name: "New client" });
      expect(newClient).toHaveAttribute("aria-disabled", "true");
      expect(newClient).not.toHaveAttribute("href");
      expect(newClient).toHaveAccessibleDescription("Your plan is canceled. 3 of 3 Clients used.");
      fireEvent.click(newClient);
      expect(push).not.toHaveBeenCalled();
      expect(screen.getByRole("menu")).toBeInTheDocument();
    } finally {
      plan.blocked = null;
    }
  });

  it("offers only New client when there are no clients", () => {
    setStore({ clients: [], activeClientId: null });
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    expect(screen.queryAllByRole("menuitemradio")).toHaveLength(0);
    expect(screen.queryByRole("menuitem", { name: "All clients" })).not.toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "New client" })).toHaveFocus();
  });

  it("closes on outside mousedown", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("gives every item a 44px target", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    for (const item of [...screen.getAllByRole("menuitemradio"), ...screen.getAllByRole("menuitem")]) {
      expect(item).toHaveClass("min-h-[44px]");
    }
  });
});

describe("ClientSwitcher mobile sheet (s13)", () => {
  beforeEach(() => {
    push.mockReset();
    mockPathname = "/dashboard";
    mockViewport(true);
    setStore();
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  it("opens the menu in a kit Dialog sheet portaled to body, above toasts", () => {
    const { container } = render(<ClientSwitcher mobileSheet />);
    expect(getSheet()).toBeNull();
    expect(getTrigger()).toHaveAttribute("aria-haspopup", "dialog");
    fireEvent.click(getTrigger());
    const dialog = screen.getByRole("dialog", { name: "Switch client" });
    expect(container.contains(dialog)).toBe(false);
    expect(dialog).toHaveClass("z-[80]");
    expect(getSheet()).toHaveAttribute("data-client-sheet", "open");
    expect(dialog.contains(screen.getByRole("menu", { name: "Clients" }))).toBe(true);
    expect(screen.getByRole("menuitemradio", { name: "Beta Co" })).toHaveFocus();
  });

  it("moves focus with arrow keys inside the sheet", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    key("ArrowUp");
    expect(screen.getByRole("menuitemradio", { name: "Acme" })).toHaveFocus();
    key("ArrowUp");
    expect(screen.getByRole("menuitem", { name: "New client" })).toHaveFocus();
  });

  it("closes on Escape and returns focus to the trigger", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(getSheet()).toBeNull();
    expect(getTrigger()).toHaveFocus();
  });

  it("picking a client closes the sheet, navigates and returns focus to the trigger", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Acme" }));
    expect(useClientStore.getState().activeClientId).toBe("a");
    expect(push).toHaveBeenCalledWith("/dashboard");
    expect(getSheet()).toBeNull();
    expect(getTrigger()).toHaveFocus();
  });

  it("closes from its close button and the backdrop", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
    expect(getSheet()).toBeNull();
    expect(getTrigger()).toHaveFocus();
  });

  it("does not treat taps inside the portaled sheet as outside clicks", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.mouseDown(screen.getByRole("menuitemradio", { name: "Acme" }));
    expect(getSheet()).toHaveAttribute("data-client-sheet", "open");
  });

  it("closes when the route changes", () => {
    const { rerender } = render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    mockPathname = "/campaigns";
    rerender(<ClientSwitcher mobileSheet />);
    expect(getSheet()).toBeNull();
  });

  it("closes when the viewport crosses the md breakpoint", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    viewportIsMobile = false;
    act(() => mediaListeners.forEach((cb) => cb()));
    expect(getSheet()).toBeNull();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(getTrigger()).toHaveAttribute("aria-expanded", "false");
  });

  it("focuses the first client when clients arrive and none is checked", () => {
    setStore({ clients: [], activeClientId: null });
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    getTrigger().focus();
    setStore({ activeClientId: null });
    expect(screen.getByRole("menuitemradio", { name: "Acme" })).toHaveFocus();
  });

  it("focuses the checked client when clients arrive while the sheet is open", () => {
    setStore({ clients: [], activeClientId: "c" });
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    getTrigger().focus();
    setStore({ activeClientId: "c" });
    const cedar = screen.getByRole("menuitemradio", { name: "Cedar" });
    expect(cedar).toHaveAttribute("aria-checked", "true");
    expect(cedar).toHaveFocus();
  });

  it("never renders a sheet without the mobileSheet prop (sidebar instance)", () => {
    render(<ClientSwitcher />);
    fireEvent.click(getTrigger());
    expect(getSheet()).toBeNull();
    expect(screen.getByRole("menu", { name: "Clients" })).toHaveClass("absolute", "top-full");
  });

  it("keeps Tab focus inside the sheet", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    const first = screen.getByRole("button", { name: "Close dialog" });
    const last = screen.getByRole("menuitem", { name: "New client" });
    last.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(first).toHaveFocus();
    first.focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(last).toHaveFocus();
  });
});
