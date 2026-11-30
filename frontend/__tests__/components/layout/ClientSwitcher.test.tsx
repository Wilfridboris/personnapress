import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import type { ClientListItem } from "@/lib/types";

const push = vi.fn();
let mockPathname = "/dashboard";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push }),
}));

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
  return document.querySelector("[data-client-sheet]") as HTMLElement;
}

describe("ClientSwitcher mobile bottom sheet (Story 22.4)", () => {
  beforeEach(() => {
    push.mockReset();
    mockPathname = "/dashboard";
    mockViewport(true);
    setStore();
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  it("renders a closed, inert, translated-out sheet portaled to body", () => {
    const { container } = render(<ClientSwitcher mobileSheet />);
    const sheet = getSheet();
    expect(sheet).toBeTruthy();
    expect(container.contains(sheet)).toBe(false);
    expect(document.body.contains(sheet)).toBe(true);
    expect(sheet).toHaveAttribute("data-client-sheet", "closed");
    expect(sheet).toHaveAttribute("inert");
    expect(sheet).toHaveAttribute("aria-hidden", "true");
    expect(sheet).toHaveClass("translate-y-full");
    expect(screen.getByTestId("client-sheet-backdrop")).toHaveClass("opacity-0", "pointer-events-none");
  });

  it("opens as a labelled bottom sheet with backdrop and focuses the selected row", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    const sheet = screen.getByRole("dialog", { name: "Switch client" });
    expect(sheet).toBe(getSheet());
    expect(sheet).toHaveAttribute("data-client-sheet", "open");
    expect(sheet).not.toHaveAttribute("inert");
    for (const cls of [
      "fixed",
      "bottom-0",
      "inset-x-0",
      "max-h-[60dvh]",
      "overflow-y-auto",
      "border-t",
      "border-[#111111]",
      "bg-[#FFFFFF]",
      "rounded-none",
      "translate-y-0",
      "transition-transform",
      "duration-300",
      "motion-reduce:transition-none",
      "z-[70]",
    ]) {
      expect(sheet).toHaveClass(cls);
    }
    const backdrop = screen.getByTestId("client-sheet-backdrop");
    expect(backdrop).toHaveClass("fixed", "inset-0", "bg-[#111111]/40", "z-[60]", "opacity-100");
    expect(backdrop).not.toHaveClass("pointer-events-none");
    expect(screen.getByRole("option", { name: "Beta Co" })).toHaveFocus();
    // No desktop dropdown on mobile.
    expect(screen.getAllByRole("listbox")).toHaveLength(1);
    expect(sheet.contains(screen.getByRole("listbox"))).toBe(true);
  });

  it("focuses the first row when no client is selected", () => {
    setStore({ activeClientId: null });
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    expect(screen.getByRole("option", { name: "Acme" })).toHaveFocus();
  });

  it("gives every row and link a 44px target", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    for (const opt of screen.getAllByRole("option")) {
      expect(opt).toHaveClass("min-h-[44px]");
    }
    expect(screen.getByRole("link", { name: "New client" })).toHaveClass("min-h-[44px]");
  });

  it("shows a 44px Upgrade plan link at the plan limit", () => {
    setStore({ planAtLimit: true });
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    expect(screen.getByRole("link", { name: "Upgrade plan" })).toHaveClass("min-h-[44px]");
    expect(screen.queryByRole("link", { name: "New client" })).not.toBeInTheDocument();
  });

  it("closes on backdrop tap and returns focus to the trigger", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    const backdrop = screen.getByTestId("client-sheet-backdrop");
    fireEvent.mouseDown(backdrop);
    // Mousedown on the backdrop is not an outside click; the tap closes it.
    expect(getSheet()).toHaveAttribute("data-client-sheet", "open");
    fireEvent.click(backdrop);
    expect(getSheet()).toHaveAttribute("data-client-sheet", "closed");
    expect(getSheet()).toHaveClass("translate-y-full");
    expect(getTrigger()).toHaveFocus();
  });

  it("closes on Escape and returns focus to the trigger", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(getSheet()).toHaveAttribute("data-client-sheet", "closed");
    expect(getTrigger()).toHaveFocus();
  });

  it("does not treat taps inside the portaled sheet as outside clicks", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.mouseDown(screen.getByRole("option", { name: "Acme" }));
    expect(getSheet()).toHaveAttribute("data-client-sheet", "open");
  });

  it("picking a client closes the sheet, navigates and parks focus on the trigger", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.click(screen.getByRole("option", { name: "Acme" }));
    expect(useClientStore.getState().activeClientId).toBe("a");
    expect(push).toHaveBeenCalledWith("/dashboard");
    expect(getSheet()).toHaveAttribute("data-client-sheet", "closed");
    expect(getTrigger()).toHaveFocus();
  });

  it("tapping a sheet link closes the sheet and focuses the trigger", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.click(screen.getByRole("link", { name: "New client" }));
    expect(getSheet()).toHaveAttribute("data-client-sheet", "closed");
    expect(getTrigger()).toHaveFocus();
  });

  it("has a sticky header with a 44px close button", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    const close = screen.getByRole("button", { name: "Close client list" });
    expect(close).toHaveClass("min-h-[44px]", "min-w-[44px]", "rounded-none");
    expect(close.querySelector("svg")).toBeTruthy();
    const header = close.parentElement as HTMLElement;
    expect(header).toHaveClass("sticky", "top-0", "bg-[#FFFFFF]");
    expect(header).toContainElement(screen.getByRole("heading", { name: "Switch client" }));
    fireEvent.click(close);
    expect(getSheet()).toHaveAttribute("data-client-sheet", "closed");
    expect(getTrigger()).toHaveFocus();
  });

  it("closes when the route changes", () => {
    const { rerender } = render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    mockPathname = "/campaigns";
    rerender(<ClientSwitcher mobileSheet />);
    expect(getSheet()).toHaveAttribute("data-client-sheet", "closed");
  });

  it("closes when the viewport crosses the md breakpoint", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    viewportIsMobile = false;
    act(() => mediaListeners.forEach((cb) => cb()));
    expect(getSheet()).toBeNull();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(getTrigger()).toHaveAttribute("aria-expanded", "false");
  });

  it("focuses the first row when clients arrive while the sheet is open", () => {
    setStore({ clients: [], activeClientId: null });
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    getTrigger().focus();
    setStore({ activeClientId: null });
    expect(screen.getByRole("option", { name: "Acme" })).toHaveFocus();
  });

  it("never renders a sheet without the mobileSheet prop (sidebar instance)", () => {
    render(<ClientSwitcher />);
    expect(getSheet()).toBeNull();
    fireEvent.click(getTrigger());
    expect(getSheet()).toBeNull();
    expect(screen.getByRole("listbox", { name: "Client list" })).toHaveClass("absolute", "top-full");
  });

  it("keeps Tab focus inside the sheet", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    const first = screen.getByRole("button", { name: "Close client list" });
    const last = screen.getByRole("link", { name: "New client" });
    last.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(first).toHaveFocus();
    first.focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(last).toHaveFocus();
  });
});

describe("ClientSwitcher desktop dropdown (Story 22.4)", () => {
  beforeEach(() => {
    mockViewport(false);
    setStore();
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
  });

  it("renders the existing absolute dropdown and no portal sheet", () => {
    const { container } = render(<ClientSwitcher mobileSheet />);
    expect(getSheet()).toBeNull();
    fireEvent.click(getTrigger());
    const listbox = screen.getByRole("listbox", { name: "Client list" });
    expect(container.contains(listbox)).toBe(true);
    expect(listbox).toHaveClass(
      "absolute",
      "top-full",
      "left-0",
      "z-50",
      "w-60",
      "bg-[#F9F9F6]",
      "border",
      "border-[#111111]",
      "shadow-[4px_4px_0px_#111111]",
      "py-1"
    );
    expect(getTrigger()).toHaveAttribute("aria-haspopup", "listbox");
  });

  it("closes on outside mousedown", () => {
    render(<ClientSwitcher mobileSheet />);
    fireEvent.click(getTrigger());
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });
});
