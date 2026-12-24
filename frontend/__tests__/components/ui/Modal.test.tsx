import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { Dialog } from "@/components/ui/Dialog";
import { Modal } from "@/components/ui/Modal";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import { UpgradePromptModal } from "@/components/common/UpgradePromptModal";
import { RevoiceButton } from "@/components/campaigns/RevoiceButton";
import { useUIStore } from "@/lib/stores/useUIStore";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/campaigns",
}));

function getPanel(): HTMLElement {
  // The panel is the parent of the header row that holds the title.
  return screen.getByRole("heading", { level: 2 }).parentElement!.parentElement as HTMLElement;
}

describe("Modal mobile full-screen pattern (Story 22.4)", () => {
  it("keeps the desktop card classes and adds max-md full-screen classes", () => {
    render(
      <Modal isOpen onClose={() => {}} title="Example">
        <p>Body</p>
      </Modal>
    );
    const panel = getPanel();
    // Desktop (>= md) classes unchanged.
    for (const cls of ["bg-paper", "border", "border-ink", "shadow-brutal", "w-full", "max-w-lg", "mx-4", "p-6", "animate-fade-in-up"]) {
      expect(panel).toHaveClass(cls);
    }
    // Mobile full-screen.
    for (const cls of [
      "max-md:fixed",
      "max-md:inset-0",
      "max-md:overflow-y-auto",
      "max-md:bg-[#FFFFFF]",
      "max-md:border-0",
      "max-md:shadow-none",
      "max-md:max-w-none",
      "max-md:mx-0",
      "max-md:animate-none",
      "max-md:overscroll-contain",
      "max-md:flex",
      "max-md:flex-col",
      "max-md:[&_input]:text-base",
      "max-md:[&_textarea]:text-base",
      "max-md:[&_select]:text-base",
    ]) {
      expect(panel).toHaveClass(cls);
    }
  });

  it("styles any data-modal-actions row as a sticky full-width bottom bar on mobile", () => {
    render(
      <Modal isOpen onClose={() => {}} title="Example">
        <div data-modal-actions>
          <button type="button">OK</button>
        </div>
      </Modal>
    );
    const panel = getPanel();
    for (const cls of [
      "max-md:[&_[data-modal-actions]]:sticky",
      "max-md:[&_[data-modal-actions]]:mt-auto",
      "max-md:[&_[data-modal-actions]]:-mx-6",
      "max-md:[&_[data-modal-actions]]:-mb-6",
      "max-md:[&_[data-modal-actions]]:border-t",
      "max-md:[&_[data-modal-actions]]:border-[#111111]",
      "max-md:[&_[data-modal-actions]]:p-4",
      "max-md:[&_[data-modal-actions]]:flex",
      "max-md:[&_[data-modal-actions]]:gap-3",
      "max-md:[&_[data-modal-actions]]:bg-[#FFFFFF]",
      "max-md:[&_[data-modal-actions]>*]:flex-1",
    ]) {
      expect(panel).toHaveClass(cls);
    }
    expect(panel).not.toHaveClass("max-md:pb-[96px]");
    expect(panel.style.getPropertyValue("--kb-offset")).toBe("0px");
  });

  // `bottom` of a sticky bar counts from inside the panel's padding. Unless it
  // takes that padding off, scrolled content shows in a gap below the bar.
  it.each(["dialog", "sheet"] as const)("puts the bar on the bottom edge of a %s, not above its padding", (variant) => {
    render(
      <Dialog isOpen onClose={() => {}} title="Example" variant={variant}>
        <div data-modal-actions>
          <button type="button">OK</button>
        </div>
      </Dialog>
    );
    const classes = [...getPanel().classList];
    const paddings = classes.flatMap((cls) => /^(?:max-md:)?(?:p|pb)-(.+)$/.exec(cls)?.[1] ?? []);
    expect(paddings).toHaveLength(1);
    const padding = Number(paddings[0]);
    const onBar = "max-md:[&_[data-modal-actions]]:";
    expect(classes.filter((cls) => cls.startsWith(`${onBar}bottom-`))).toEqual([
      `${onBar}bottom-[calc(var(--kb-offset,0px)-${padding * 0.25}rem)]`,
    ]);
    expect(classes).toContain(`${onBar}-mb-${padding}`);
  });

  it("locks body scroll while open and restores the previous value", () => {
    document.body.style.overflow = "clip";
    const { rerender } = render(
      <Modal isOpen onClose={() => {}} title="Example">
        <p>Body</p>
      </Modal>
    );
    expect(document.body.style.overflow).toBe("hidden");
    rerender(
      <Modal isOpen={false} onClose={() => {}} title="Example">
        <p>Body</p>
      </Modal>
    );
    expect(document.body.style.overflow).toBe("clip");
    document.body.style.overflow = "";
  });

  it("lifts the action bar above the on-screen keyboard via --kb-offset", () => {
    const listeners: Record<string, () => void> = {};
    const vv = {
      height: 800,
      offsetTop: 0,
      addEventListener: (type: string, cb: () => void) => {
        listeners[type] = cb;
      },
      removeEventListener: vi.fn(),
    };
    const original = Object.getOwnPropertyDescriptor(window, "visualViewport");
    Object.defineProperty(window, "visualViewport", { configurable: true, value: vv });
    const originalInner = window.innerHeight;
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
    try {
      render(
        <Modal isOpen onClose={() => {}} title="Example">
          <p>Body</p>
        </Modal>
      );
      const panel = getPanel();
      expect(panel.style.getPropertyValue("--kb-offset")).toBe("0px");
      vv.height = 500;
      act(() => listeners.resize());
      expect(panel.style.getPropertyValue("--kb-offset")).toBe("300px");
    } finally {
      if (original) Object.defineProperty(window, "visualViewport", original);
      else delete (window as { visualViewport?: unknown }).visualViewport;
      Object.defineProperty(window, "innerHeight", { configurable: true, value: originalInner });
    }
  });

  it("renders a lucide X close button with a 44px mobile target that calls onClose", () => {
    const onClose = vi.fn();
    render(
      <Modal isOpen onClose={onClose} title="Example">
        <p>Body</p>
      </Modal>
    );
    const close = screen.getByRole("button", { name: "Close dialog" });
    expect(close).toHaveClass("max-md:min-h-[44px]", "max-md:min-w-[44px]", "rounded-none");
    expect(close.querySelector("svg")).toHaveClass("size-5");
    expect(close.textContent).toBe("");
    fireEvent.click(close);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("does not change open, close or Escape behavior", () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <Modal isOpen={false} onClose={onClose} title="Example">
        <p>Body</p>
      </Modal>
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    rerender(
      <Modal isOpen onClose={onClose} title="Example">
        <p>Body</p>
      </Modal>
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("ConfirmModal marks its button row as the mobile action bar", () => {
    render(
      <ConfirmModal
        isOpen
        onClose={() => {}}
        onConfirm={() => {}}
        title="Delete?"
        description="Sure?"
        confirmLabel="Delete"
      />
    );
    const row = screen.getByRole("button", { name: "Delete" }).parentElement!;
    expect(row).toHaveAttribute("data-modal-actions");
    expect(row).toContainElement(screen.getByRole("button", { name: "Cancel" }));
  });
});

describe("Former custom dialogs use the shared Dialog (Story 22.4, Kit 4.4)", () => {
  beforeEach(() => {
    act(() => {
      useUIStore.setState({ upgradePromptMessage: null });
    });
  });

  it("UpgradePromptModal is full screen on mobile with an X close and action bar", () => {
    act(() => {
      useUIStore.setState({ upgradePromptMessage: "Upgrade to continue." });
    });
    render(<UpgradePromptModal />);
    const panel = getPanel();
    expect(panel).toHaveClass("max-md:fixed", "max-md:inset-0", "max-md:bg-[#FFFFFF]", "max-md:[&_[data-modal-actions]]:-mx-6");
    expect(panel).toHaveClass("max-w-[400px]", "mx-4", "p-6");

    const close = screen.getByRole("button", { name: "Close dialog" });
    expect(close).toHaveClass("max-md:min-h-[44px]", "max-md:min-w-[44px]");
    expect(screen.getByRole("link", { name: "See plans" }).parentElement).toHaveAttribute(
      "data-modal-actions"
    );
    fireEvent.click(close);
    expect(useUIStore.getState().upgradePromptMessage).toBeNull();
  });

  it("RevoiceButton confirm is full screen on mobile with an X close and action bar", () => {
    render(<RevoiceButton campaignId="c1" campaignTitle="My campaign" />);
    fireEvent.click(screen.getByRole("button", { name: "Re-voice: My campaign" }));
    const panel = getPanel();
    expect(panel).toHaveClass("max-md:fixed", "max-md:inset-0", "max-md:bg-[#FFFFFF]", "max-md:rounded-none");
    expect(panel).toHaveClass("max-w-lg", "p-6");
    expect(screen.getByRole("button", { name: "Create re-voiced Campaign" }).parentElement).toHaveAttribute(
      "data-modal-actions"
    );
    fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("Dialog focus trap skips display:none elements (Story 22.4)", () => {
  it("wraps Tab between visible actions when a md:hidden button is not displayed", () => {
    const realGetComputedStyle = window.getComputedStyle.bind(window);
    const spy = vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element, pseudo?: string | null) => {
      const style = realGetComputedStyle(el, pseudo);
      if ((el as HTMLElement).getAttribute?.("aria-label") === "Close dialog") {
        return new Proxy(style, {
          get: (target, prop) => {
            if (prop === "display") return "none";
            const value = Reflect.get(target, prop);
            return typeof value === "function" ? value.bind(target) : value;
          },
        });
      }
      return style;
    });
    try {
      render(<RevoiceButton campaignId="c1" campaignTitle="My campaign" />);
      fireEvent.click(screen.getByRole("button", { name: "Re-voice: My campaign" }));
      const confirm = screen.getByRole("button", { name: "Create re-voiced Campaign" });
      const cancel = screen.getByRole("button", { name: "Cancel" });

      cancel.focus();
      fireEvent.keyDown(document, { key: "Tab" });
      expect(confirm).toHaveFocus();

      confirm.focus();
      fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
      expect(cancel).toHaveFocus();
    } finally {
      spy.mockRestore();
    }
  });

  it("also skips elements inside an inert or hidden ancestor", async () => {
    const { getVisibleFocusable } = await import("@/components/ui/Modal");
    const root = document.createElement("div");
    root.innerHTML =
      '<button>a</button><div inert><button>b</button></div><div hidden><button>c</button></div><button>d</button>';
    document.body.appendChild(root);
    expect(getVisibleFocusable(root).map((b) => b.textContent)).toEqual(["a", "d"]);
    root.remove();
  });
});
