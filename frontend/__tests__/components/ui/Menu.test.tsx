import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { Pencil, Trash2 } from "lucide-react";
import { Menu, type MenuItem } from "@/components/ui/Menu";

function setup(overrides: Partial<MenuItem>[] = []) {
  const edit = vi.fn();
  const replace = vi.fn();
  const remove = vi.fn();
  const base: MenuItem[] = [
    { id: "alt", label: "Edit alt text", icon: Pencil, onSelect: edit },
    { id: "replace", label: "Replace", onSelect: replace },
    { id: "remove", label: "Remove", icon: Trash2, onSelect: remove, tone: "danger" },
  ];
  const items: MenuItem[] = base.map((item, i) => ({ ...item, ...(overrides[i] ?? {}) }));
  render(
    <>
      <Menu label="Options for image 2, Spring banner" items={items} />
      <button type="button">After</button>
    </>,
  );
  const trigger = screen.getByRole("button", { name: "Options for image 2, Spring banner" });
  return { trigger, edit, replace, remove };
}

const menuItems = () => screen.getAllByRole("menuitem");

describe("Menu (kit, Story 34-19)", () => {
  it("is a 44px button named for its item that opens a role=menu and focuses the first item", () => {
    const { trigger } = setup();
    expect(trigger).toHaveClass("size-11");
    expect(trigger).toHaveAttribute("aria-haspopup", "menu");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("menu", { name: "Options for image 2, Spring banner" });
    expect(trigger).toHaveAttribute("aria-controls", menu.id);
    expect(menuItems().map((i) => i.textContent)).toEqual(["Edit alt text", "Replace", "Remove"]);
    expect(menuItems()[0]).toHaveFocus();
  });

  it("moves with the arrow keys, wraps, and jumps with Home and End", () => {
    const { trigger } = setup();
    fireEvent.click(trigger);
    const [first, second, third] = menuItems();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(second).toHaveFocus();
    fireEvent.keyDown(second, { key: "End" });
    expect(third).toHaveFocus();
    fireEvent.keyDown(third, { key: "ArrowDown" });
    expect(first).toHaveFocus();
    fireEvent.keyDown(first, { key: "ArrowUp" });
    expect(third).toHaveFocus();
    fireEvent.keyDown(third, { key: "Home" });
    expect(first).toHaveFocus();
  });

  it("opens on the last item with ArrowUp on the button", () => {
    const { trigger } = setup();
    fireEvent.keyDown(trigger, { key: "ArrowUp" });
    expect(menuItems()[2]).toHaveFocus();
  });

  it("closes on Esc and returns focus to the button", () => {
    const { trigger } = setup();
    fireEvent.click(trigger);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("chooses an item, closes and puts focus back on the button", () => {
    const { trigger, replace } = setup();
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("menuitem", { name: "Replace" }));
    expect(replace).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("keeps a disabled item focusable with aria-disabled and a visible reason, and never runs it", () => {
    const { trigger, remove } = setup([{}, {}, { disabledReason: "Make another image featured first." }]);
    fireEvent.click(trigger);
    const item = screen.getByRole("menuitem", { name: /Remove/ });
    expect(item).toHaveAttribute("aria-disabled", "true");
    expect(item).toHaveAccessibleDescription("Make another image featured first.");
    expect(screen.getByText("Make another image featured first.")).toBeVisible();
    fireEvent.keyDown(menuItems()[0], { key: "End" });
    expect(item).toHaveFocus();
    fireEvent.click(item);
    expect(remove).not.toHaveBeenCalled();
    expect(screen.getByRole("menu")).toBeInTheDocument();
  });

  it("closes when the pointer goes down outside", () => {
    const { trigger } = setup();
    fireEvent.click(trigger);
    fireEvent.mouseDown(screen.getByRole("button", { name: "After" }));
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("closes on Tab and hands focus back to the button so Tab moves on from it", () => {
    const { trigger } = setup();
    fireEvent.click(trigger);
    fireEvent.keyDown(menuItems()[0], { key: "Tab" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("flips to the end edge when the menu would leave the viewport on the right", () => {
    const rect = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const right = this.getAttribute("role") === "menu" ? window.innerWidth + 40 : 10;
      return { left: right - 256, right, top: 0, bottom: 0, width: 256, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    try {
      render(<Menu label="Options" items={[{ id: "a", label: "A", onSelect: vi.fn() }]} align="start" />);
      fireEvent.click(screen.getByRole("button", { name: "Options" }));
      const menu = screen.getByRole("menu");
      expect(menu).toHaveAttribute("data-align", "end");
      expect(menu).toHaveClass("right-0", "max-w-[calc(100vw-1rem)]");
    } finally {
      rect.mockRestore();
    }
  });

  it("keeps the start edge when the menu fits", () => {
    render(<Menu label="Options" items={[{ id: "a", label: "A", onSelect: vi.fn() }]} align="start" />);
    fireEvent.click(screen.getByRole("button", { name: "Options" }));
    expect(screen.getByRole("menu")).toHaveAttribute("data-align", "start");
  });

  it("stops Esc at the menu, so a Dialog around it stays open", () => {
    const outer = vi.fn();
    document.addEventListener("keydown", outer);
    try {
      const { trigger } = setup();
      fireEvent.click(trigger);
      const esc = fireEvent.keyDown(menuItems()[1], { key: "Escape" });
      expect(esc).toBe(false); // default prevented
      expect(outer).not.toHaveBeenCalled();
      expect(screen.queryByRole("menu")).toBeNull();
      expect(trigger).toHaveFocus();
    } finally {
      document.removeEventListener("keydown", outer);
    }
  });
});
