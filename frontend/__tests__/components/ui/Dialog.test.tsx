import { describe, it, expect, vi, afterEach } from "vitest";
import { StrictMode, useRef, useState } from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { Dialog } from "@/components/ui/Dialog";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Modal } from "@/components/ui/Modal";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import * as kit from "@/components/ui";

/** Lets queued microtasks (the H1 fallback) run. */
async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve();
  });
}

function panelOf(dialog: HTMLElement): HTMLElement {
  return dialog.querySelector("[data-dialog-panel]") as HTMLElement;
}

afterEach(() => {
  document.body.style.overflow = "";
});

it("wraps a title without spaces, so the Close button stays on screen", () => {
  render(<Dialog isOpen onClose={() => {}} title={`Disconnect ${"x".repeat(80)}?`}>x</Dialog>);
  expect(screen.getByRole("heading", { level: 2 })).toHaveClass("min-w-0", "[overflow-wrap:anywhere]");
});

/** A button that opens a Dialog, with no triggerRef wired. */
function Opener({ withH1 = false }: { withH1?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      {withH1 && <h1>Page title</h1>}
      <button type="button" onClick={() => setOpen(true)}>
        Open
      </button>
      <Dialog isOpen={open} onClose={() => setOpen(false)} title="Example">
        <button type="button">Inside</button>
      </Dialog>
    </>
  );
}

describe("Dialog focus return (Kit 4.4)", () => {
  it("returns focus to the opening button on Esc without a triggerRef", () => {
    render(<Opener />);
    const open = screen.getByRole("button", { name: "Open" });
    open.focus();
    fireEvent.click(open);
    expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(open).toHaveFocus();
  });

  it("returns focus after the close button and the backdrop", () => {
    render(<Opener />);
    const open = screen.getByRole("button", { name: "Open" });
    open.focus();
    fireEvent.click(open);
    fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
    expect(open).toHaveFocus();

    fireEvent.click(open);
    const backdrop = screen.getByRole("dialog").querySelector('[aria-hidden="true"]') as HTMLElement;
    fireEvent.click(backdrop);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(open).toHaveFocus();
  });

  it("remembers the opener even when a field inside takes focus with autoFocus", () => {
    function WithAutoFocus() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open
          </button>
          <Dialog isOpen={open} onClose={() => setOpen(false)} title="Name it">
            <input aria-label="Name" autoFocus />
          </Dialog>
        </>
      );
    }
    render(<WithAutoFocus />);
    const open = screen.getByRole("button", { name: "Open" });
    open.focus();
    fireEvent.click(open);
    expect(screen.getByLabelText("Name")).toHaveFocus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(open).toHaveFocus();
  });

  it("prefers a connected triggerRef over the remembered opener", () => {
    function WithTrigger() {
      const [open, setOpen] = useState(false);
      const target = useRef<HTMLButtonElement>(null);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open
          </button>
          <button type="button" ref={target}>
            Target
          </button>
          <Dialog isOpen={open} onClose={() => setOpen(false)} title="Example" triggerRef={target}>
            <p>Body</p>
          </Dialog>
        </>
      );
    }
    render(<WithTrigger />);
    const open = screen.getByRole("button", { name: "Open" });
    open.focus();
    fireEvent.click(open);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("button", { name: "Target" })).toHaveFocus();
  });

  it("leaves focus where the caller moved it before closing", () => {
    function MovesFocus() {
      const [open, setOpen] = useState(false);
      const editor = useRef<HTMLTextAreaElement>(null);
      return (
        <>
          <textarea ref={editor} aria-label="Editor" />
          <button type="button" onClick={() => setOpen(true)}>
            Open
          </button>
          <Dialog isOpen={open} onClose={() => setOpen(false)} title="Insert link">
            <button
              type="button"
              onClick={() => {
                editor.current?.focus();
                setOpen(false);
              }}
            >
              Apply
            </button>
          </Dialog>
        </>
      );
    }
    render(<MovesFocus />);
    const open = screen.getByRole("button", { name: "Open" });
    open.focus();
    fireEvent.click(open);
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(screen.getByLabelText("Editor")).toHaveFocus();
  });

  it("focuses the first h1 when the opener was removed while open", async () => {
    function RemovesOpener() {
      const [open, setOpen] = useState(false);
      const [rowGone, setRowGone] = useState(false);
      return (
        <>
          <h1>Tokens</h1>
          {!rowGone && (
            <button type="button" onClick={() => setOpen(true)}>
              Revoke row
            </button>
          )}
          <Dialog isOpen={open} onClose={() => setOpen(false)} title="Revoke?">
            <button
              type="button"
              onClick={() => {
                setRowGone(true);
                setOpen(false);
              }}
            >
              Revoke
            </button>
          </Dialog>
        </>
      );
    }
    render(<RemovesOpener />);
    const row = screen.getByRole("button", { name: "Revoke row" });
    row.focus();
    fireEvent.click(row);
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    await flushMicrotasks();
    const h1 = screen.getByRole("heading", { level: 1 });
    expect(h1).toHaveAttribute("tabindex", "-1");
    expect(h1).toHaveFocus();
  });

  it("does not take focus for the h1 when something else already has it", async () => {
    function OtherTakesFocus() {
      const [open, setOpen] = useState(false);
      const [rowGone, setRowGone] = useState(false);
      return (
        <>
          <h1>Tokens</h1>
          <input aria-label="Search" />
          {!rowGone && (
            <button type="button" onClick={() => setOpen(true)}>
              Row
            </button>
          )}
          <Dialog isOpen={open} onClose={() => setOpen(false)} title="Remove?">
            <button
              type="button"
              onClick={() => {
                setRowGone(true);
                setOpen(false);
              }}
            >
              Remove
            </button>
          </Dialog>
        </>
      );
    }
    render(<OtherTakesFocus />);
    const row = screen.getByRole("button", { name: "Row" });
    row.focus();
    fireEvent.click(row);
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    // Something focuses before the microtask runs.
    screen.getByLabelText("Search").focus();
    await flushMicrotasks();
    expect(screen.getByLabelText("Search")).toHaveFocus();
    expect(screen.getByRole("heading", { level: 1 })).not.toHaveAttribute("tabindex");
  });

  it("keeps focus inside on open and still returns it under StrictMode", () => {
    render(
      <StrictMode>
        <Opener />
      </StrictMode>
    );
    const open = screen.getByRole("button", { name: "Open" });
    open.focus();
    fireEvent.click(open);
    expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(open).toHaveFocus();
  });

  it("hands focus to a dialog that opens as another closes, then back to the first opener", () => {
    function Chain() {
      const [first, setFirst] = useState(false);
      const [second, setSecond] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setFirst(true)}>
            Open first
          </button>
          <Dialog isOpen={first} onClose={() => setFirst(false)} title="First">
            <button
              type="button"
              onClick={() => {
                setFirst(false);
                setSecond(true);
              }}
            >
              Next
            </button>
          </Dialog>
          <Dialog isOpen={second} onClose={() => setSecond(false)} title="Second">
            <button type="button">Second action</button>
          </Dialog>
        </>
      );
    }
    render(<Chain />);
    const open = screen.getByRole("button", { name: "Open first" });
    open.focus();
    fireEvent.click(open);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const second = screen.getByRole("dialog");
    expect(second).toHaveAccessibleName("Second");
    expect(second).toContainElement(document.activeElement as HTMLElement);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(open).toHaveFocus();
  });
});

describe("Dialog stack (Kit 4.4)", () => {
  function Nested() {
    const [outer, setOuter] = useState(false);
    const [inner, setInner] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOuter(true)}>
          Open outer
        </button>
        <Dialog isOpen={outer} onClose={() => setOuter(false)} title="Outer">
          <button type="button" onClick={() => setInner(true)}>
            Ask
          </button>
        </Dialog>
        {/* A sibling, never inside the outer panel. */}
        <ConfirmDialog
          isOpen={inner}
          onClose={() => setInner(false)}
          onConfirm={() => {
            setInner(false);
            setOuter(false);
          }}
          title="Sure?"
          confirmLabel="Close both"
        />
      </>
    );
  }

  it("closes only the top dialog on Esc and returns focus into the lower one", () => {
    render(<Nested />);
    const open = screen.getByRole("button", { name: "Open outer" });
    open.focus();
    fireEvent.click(open);
    const ask = screen.getByRole("button", { name: "Ask" });
    ask.focus();
    fireEvent.click(ask);
    expect(screen.getAllByRole("dialog")).toHaveLength(2);

    fireEvent.keyDown(document, { key: "Escape" });
    const dialogs = screen.getAllByRole("dialog");
    expect(dialogs).toHaveLength(1);
    expect(dialogs[0]).toHaveAccessibleName("Outer");
    expect(ask).toHaveFocus();
    expect(document.body.style.overflow).toBe("hidden");
  });

  it("traps Tab in the top dialog only", () => {
    render(<Nested />);
    fireEvent.click(screen.getByRole("button", { name: "Open outer" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    const top = screen.getAllByRole("dialog")[1];
    const cancel = screen.getByRole("button", { name: "Cancel" });
    cancel.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    // Wraps to the first focusable of the top dialog (its close button).
    expect(top).toContainElement(document.activeElement as HTMLElement);
  });

  it("closing both at once ends on the lower dialog's opener and restores scroll", () => {
    document.body.style.overflow = "auto";
    render(<Nested />);
    const open = screen.getByRole("button", { name: "Open outer" });
    open.focus();
    fireEvent.click(open);
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    fireEvent.click(screen.getByRole("button", { name: "Close both" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(open).toHaveFocus();
    expect(document.body.style.overflow).toBe("auto");
  });
});

describe("Dialog size and variant (Kit 4.4)", () => {
  it.each([
    ["sm", "max-w-[400px]"],
    ["md", "max-w-lg"],
    ["lg", "max-w-[720px]"],
  ] as const)("size %s sets %s", (size, cls) => {
    render(
      <Dialog isOpen onClose={() => {}} title="Sized" size={size}>
        <p>Body</p>
      </Dialog>
    );
    expect(panelOf(screen.getByRole("dialog"))).toHaveClass(cls);
  });

  it("defaults to a centred md dialog", () => {
    render(
      <Dialog isOpen onClose={() => {}} title="Default">
        <p>Body</p>
      </Dialog>
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveClass("items-center", "justify-center");
    expect(panelOf(dialog)).toHaveClass("max-w-lg", "border", "shadow-brutal", "animate-fade-in-up");
  });

  it("renders a sheet full height on the right with a left ink border and the same mobile pattern", () => {
    render(
      <Dialog isOpen onClose={() => {}} title="Sheet" variant="sheet" size="sm">
        <p>Body</p>
      </Dialog>
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveClass("justify-end", "items-stretch");
    const panel = panelOf(dialog);
    expect(panel).toHaveClass("h-full", "border-l", "border-ink", "animate-slide-in-right", "max-w-[400px]");
    expect(panel).not.toHaveClass("shadow-brutal");
    expect(panel).toHaveClass("max-md:fixed", "max-md:inset-0", "max-md:max-w-none");
  });

  it("opens in 150 ms", () => {
    render(
      <Dialog isOpen onClose={() => {}} title="Timed">
        <p>Body</p>
      </Dialog>
    );
    expect(panelOf(screen.getByRole("dialog")).style.animationDuration).toBe("150ms");
  });

  it("titles with an h2 in font-display and labels the dialog with it", () => {
    render(
      <Dialog isOpen onClose={() => {}} title="Heading">
        <p>Body</p>
      </Dialog>
    );
    const h2 = screen.getByRole("heading", { level: 2, name: "Heading" });
    expect(h2).toHaveClass("font-display");
    expect(h2).not.toHaveClass("font-heading");
    expect(screen.getByRole("dialog")).toHaveAccessibleName("Heading");
  });

  it("focuses initialFocusRef, else the first visible focusable", () => {
    function WithInitial() {
      const ref = useRef<HTMLInputElement>(null);
      return (
        <Dialog isOpen onClose={() => {}} title="Init" initialFocusRef={ref}>
          <input ref={ref} aria-label="Field" />
        </Dialog>
      );
    }
    const { unmount } = render(<WithInitial />);
    expect(screen.getByLabelText("Field")).toHaveFocus();
    unmount();

    render(
      <Dialog isOpen onClose={() => {}} title="Plain">
        <p>Body</p>
      </Dialog>
    );
    expect(screen.getByRole("button", { name: "Close dialog" })).toHaveFocus();
  });
});

describe("Dialog exports (Kit 4.4)", () => {
  it("keeps Modal and ConfirmModal as aliases and exports everything from the kit index", () => {
    expect(Modal).toBe(Dialog);
    expect(ConfirmModal).toBe(ConfirmDialog);
    expect(kit.Dialog).toBe(Dialog);
    expect(kit.ConfirmDialog).toBe(ConfirmDialog);
    expect(kit.Modal).toBe(Dialog);
    expect(kit.ConfirmModal).toBe(ConfirmDialog);
  });

  it("re-exports the mobile helpers from Modal", async () => {
    const legacy = await import("@/components/ui/Modal");
    const current = await import("@/components/ui/Dialog");
    expect(legacy.MODAL_MOBILE_PANEL_CLASSES).toBe(current.MODAL_MOBILE_PANEL_CLASSES);
    expect(legacy.MODAL_CLOSE_BUTTON_CLASSES).toBe(current.MODAL_CLOSE_BUTTON_CLASSES);
    expect(legacy.getVisibleFocusable).toBe(current.getVisibleFocusable);
    expect("MODAL_MOBILE_PANEL_CLASSES_P8" in legacy).toBe(false);
  });

  it("ignores an Esc that something inside already handled", () => {
    const onClose = vi.fn();
    render(
      <Dialog isOpen onClose={onClose} title="Menu inside">
        <input aria-label="Combobox" onKeyDown={(e) => e.key === "Escape" && e.preventDefault()} />
      </Dialog>
    );
    fireEvent.keyDown(screen.getByLabelText("Combobox"), { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("blocks Esc, backdrop and X when not dismissible", () => {
    const onClose = vi.fn();
    render(
      <Dialog isOpen onClose={onClose} title="Busy" dismissible={false}>
        <p>Body</p>
      </Dialog>
    );
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByRole("dialog").querySelector('[aria-hidden="true"]') as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Close dialog" })).toBeDisabled();
  });

  it("calls the latest onClose", () => {
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = render(
      <Dialog isOpen onClose={first} title="Latest">
        <p>Body</p>
      </Dialog>
    );
    rerender(
      <Dialog isOpen onClose={second} title="Latest">
        <p>Body</p>
      </Dialog>
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });
});

describe("Dialog returnFocus", () => {
  function Chooser() {
    const [open, setOpen] = useState(false);
    const [chosen, setChosen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => { setChosen(false); setOpen(true); }}>
          Open
        </button>
        <Dialog isOpen={open} onClose={() => setOpen(false)} title="Example" returnFocus={!chosen}>
          <button type="button" onClick={() => { setChosen(true); setOpen(false); }}>
            Go somewhere
          </button>
        </Dialog>
      </>
    );
  }

  it("does not return focus when closed with returnFocus false in the same update", () => {
    render(<Chooser />);
    const opener = screen.getByRole("button", { name: "Open" });
    act(() => opener.focus());
    fireEvent.click(opener);
    fireEvent.click(screen.getByRole("button", { name: "Go somewhere" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).not.toBe(opener);
  });

  it("still returns focus on Esc", () => {
    render(<Chooser />);
    const opener = screen.getByRole("button", { name: "Open" });
    act(() => opener.focus());
    fireEvent.click(opener);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.activeElement).toBe(opener);
  });
});
