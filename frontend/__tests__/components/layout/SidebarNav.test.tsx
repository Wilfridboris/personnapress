import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import type { ClientListItem } from "@/lib/types";

let mockPathname = "/dashboard";
vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/layout/ClientSwitcher", () => ({ ClientSwitcher: () => null }));
vi.mock("@/hooks/useSubscription", () => ({ useSubscription: () => ({ data: undefined }) }));

import { Sidebar } from "@/components/layout/sidebar";
import { CreateDialog } from "@/components/create/CreateDialog";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useUIStore } from "@/lib/stores/useUIStore";

const clients = [{ id: "c1", name: "Acme" }] as unknown as ClientListItem[];

function mainNav() {
  return screen.getByRole("navigation", { name: "Main navigation" });
}

function linkLabels(root: HTMLElement) {
  return within(root)
    .getAllByRole("link")
    .map((a) => a.getAttribute("aria-label"));
}

describe("Sidebar from nav-items (s13)", () => {
  beforeEach(() => {
    mockPathname = "/dashboard";
    act(() => {
      useClientStore.setState({ clients, activeClientId: "c1" });
      useUIStore.setState({ isCreateDialogOpen: false });
    });
  });

  it("lists the kit section 3 order with the Client group and footer", () => {
    render(<Sidebar />);
    expect(linkLabels(mainNav())).toEqual([
      "Dashboard",
      "Content",
      "Calendar",
      "Clips",
      "Blog",
      "Plan My Week",
      "Analytics",
      "Client",
    ]);
    const group = within(mainNav()).getByRole("group", { name: "Acme" });
    expect(within(group).getByRole("link", { name: "Client" })).toHaveAttribute("href", "/clients/c1");
    expect(linkLabels(screen.getByRole("navigation", { name: "Help and account" }))).toEqual([
      "Help",
      "Account",
    ]);
    expect(within(mainNav()).getByRole("link", { name: "Content" })).toHaveAttribute("href", "/campaigns");
    expect(within(mainNav()).getByRole("link", { name: "Blog" })).toHaveAttribute("href", "/articles");
  });

  it("leads with the brand mark linking home, the wordmark only from lg", () => {
    render(<Sidebar />);
    const aside = screen.getByRole("complementary", { name: "Sidebar" });
    const home = within(aside).getByRole("link", { name: "PersonPress home" });
    expect(home).toHaveAttribute("href", "/dashboard");
    expect(home.querySelector("svg")).toHaveAttribute("fill", "currentColor");
    expect(within(home).getByText("PersonPress")).toHaveClass("hidden", "lg:inline");
  });

  it("has no My Blog, Connections or Clients entry", () => {
    render(<Sidebar />);
    const aside = screen.getByRole("complementary", { name: "Sidebar" });
    for (const name of ["My Blog", "Connections", "Clients"]) {
      expect(within(aside).queryByRole("link", { name })).toBeNull();
    }
  });

  it("hides Clips and the Client group without an active Client", () => {
    act(() => useClientStore.setState({ activeClientId: null }));
    render(<Sidebar />);
    expect(linkLabels(mainNav())).toEqual([
      "Dashboard",
      "Content",
      "Calendar",
      "Blog",
      "Plan My Week",
      "Analytics",
    ]);
    expect(within(mainNav()).queryByRole("group")).toBeNull();
  });

  it("marks Client current on /clients/{id}/voice and Clips (not Client) on /clients/{id}/clips", () => {
    mockPathname = "/clients/c1/voice";
    const { rerender } = render(<Sidebar />);
    const client = () => within(mainNav()).getByRole("link", { name: "Client" });
    const clips = () => within(mainNav()).getByRole("link", { name: "Clips" });
    expect(client()).toHaveAttribute("aria-current", "page");
    expect(clips()).not.toHaveAttribute("aria-current");
    expect(client().className).toContain("bg-highlighter");
    expect(client().className).toContain("border-ink");

    mockPathname = "/clients/c1/clips";
    rerender(<Sidebar />);
    expect(clips()).toHaveAttribute("aria-current", "page");
    expect(client()).not.toHaveAttribute("aria-current");
  });

  it("marks Content current on campaign pages", () => {
    mockPathname = "/campaigns/123";
    render(<Sidebar />);
    expect(within(mainNav()).getByRole("link", { name: "Content" })).toHaveAttribute("aria-current", "page");
  });

  it("keeps the nav list scrollable at every width", () => {
    render(<Sidebar />);
    expect(mainNav().className).toContain("overflow-y-auto");
    expect(mainNav().className).not.toMatch(/overflow-visible/);
  });

  it("shows a collapsed label tooltip on keyboard focus, hides it on Esc, without a second description", () => {
    render(<Sidebar />);
    const calendar = within(mainNav()).getByRole("link", { name: "Calendar" });
    expect(calendar).not.toHaveAttribute("aria-describedby");
    const tooltip = calendar.parentElement!.querySelector('[role="tooltip"]') as HTMLElement;
    expect(tooltip).toHaveAttribute("hidden");
    expect(tooltip).toHaveAttribute("aria-hidden", "true");

    fireEvent.focus(calendar);
    expect(tooltip).not.toHaveAttribute("hidden");
    expect(tooltip).toHaveTextContent("Calendar");
    // Fixed from the trigger's rect, so the scrolling list does not clip it.
    expect(tooltip).toHaveClass("fixed");
    expect(tooltip.style.top).not.toBe("");
    expect(tooltip.style.left).not.toBe("");

    fireEvent.keyDown(calendar, { key: "Escape" });
    expect(tooltip).toHaveAttribute("hidden");
  });

  it("shows the collapsed tooltip on hover too", () => {
    render(<Sidebar />);
    const blog = within(mainNav()).getByRole("link", { name: "Blog" });
    const tooltip = blog.parentElement!.querySelector('[role="tooltip"]') as HTMLElement;
    fireEvent.mouseEnter(blog.parentElement!);
    expect(tooltip).not.toHaveAttribute("hidden");
    fireEvent.mouseLeave(blog.parentElement!);
    expect(tooltip).toHaveAttribute("hidden");
  });

  it("Create opens the Create dialog and focus returns to it on close", () => {
    render(
      <>
        <Sidebar />
        <CreateDialog />
      </>
    );
    const create = screen.getByRole("button", { name: "Create" });
    expect(create.className).toContain("max-lg:size-11");
    const tooltip = create.parentElement!.querySelector('[role="tooltip"]') as HTMLElement;
    fireEvent.focus(create);
    expect(tooltip).toHaveTextContent("Create");

    create.focus();
    fireEvent.click(create);
    const dialog = screen.getByRole("dialog", { name: "Create" });
    expect(dialog).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close dialog" }));
    expect(screen.queryByRole("dialog", { name: "Create" })).toBeNull();
    expect(create).toHaveFocus();
  });
});

describe("Sidebar from lg up (s13)", () => {
  const original = window.matchMedia;

  beforeEach(() => {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === "(min-width: 1024px)",
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
    })) as unknown as typeof window.matchMedia;
    act(() => useClientStore.setState({ clients, activeClientId: "c1" }));
  });

  afterEach(() => {
    window.matchMedia = original;
  });

  it("mounts no label tooltips, so Esc on hover is left alone", () => {
    render(<Sidebar />);
    const aside = screen.getByRole("complementary", { name: "Sidebar" });
    expect(aside.querySelectorAll('[role="tooltip"]')).toHaveLength(0);
    const blog = within(mainNav()).getByRole("link", { name: "Blog" });
    fireEvent.mouseEnter(blog);
    const esc = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    document.dispatchEvent(esc);
    expect(esc.defaultPrevented).toBe(false);
  });
});
