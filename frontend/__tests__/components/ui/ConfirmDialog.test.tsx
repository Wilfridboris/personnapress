import { describe, it, expect, vi } from "vitest";
import { useRef } from "react";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ConfirmModal } from "@/components/ui/ConfirmModal";

const base = {
  isOpen: true,
  onClose: () => {},
  title: "Delete?",
  confirmLabel: "Delete",
};

function describedBlock(): HTMLElement {
  const id = screen.getByRole("dialog").getAttribute("aria-describedby");
  expect(id).toBeTruthy();
  return document.getElementById(id!) as HTMLElement;
}

describe("ConfirmDialog described block (Kit 4.4)", () => {
  it("renders description, consequences as a list and the irreversible line last", () => {
    render(
      <ConfirmDialog
        {...base}
        onConfirm={() => {}}
        description="Acme and everything in it."
        consequences={["12 Campaigns", "3 connections and their tokens"]}
        irreversible
      />
    );
    const block = describedBlock();
    expect(within(block).getByText("Acme and everything in it.")).toHaveClass("text-graphite");
    const list = within(block).getByRole("list");
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "12 Campaigns",
      "3 connections and their tokens",
    ]);
    const last = block.lastElementChild as HTMLElement;
    expect(last).toHaveTextContent("This cannot be undone.");
    expect(last).toHaveClass("text-ink");
    expect(last).not.toHaveClass("text-graphite");
  });

  it("keeps duplicate consequence lines", () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<ConfirmDialog {...base} onConfirm={() => {}} consequences={["Same line", "Same line"]} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(errors.mock.calls.some((c) => String(c[0]).includes("same key"))).toBe(false);
    errors.mockRestore();
  });

  it("ignores an empty description", () => {
    render(<ConfirmDialog {...base} onConfirm={() => {}} description="  " />);
    expect(screen.getByRole("dialog")).not.toHaveAttribute("aria-describedby");
    expect(screen.getByRole("dialog").querySelector("p.text-graphite")).toBeNull();
  });

  it("has no irreversible line unless asked, and no aria-describedby when nothing is described", () => {
    const { unmount } = render(
      <ConfirmDialog {...base} onConfirm={() => {}} consequences={["One thing"]} />
    );
    expect(screen.queryByText("This cannot be undone.")).not.toBeInTheDocument();
    unmount();

    render(<ConfirmDialog {...base} onConfirm={() => {}} />);
    expect(screen.getByRole("dialog")).not.toHaveAttribute("aria-describedby");
  });
});

describe("ConfirmDialog tone (Kit 4.4)", () => {
  it("danger uses the danger button and focuses Cancel", () => {
    render(<ConfirmDialog {...base} onConfirm={() => {}} tone="danger" irreversible />);
    expect(screen.getByRole("button", { name: "Delete" })).toHaveClass("bg-danger");
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    expect(describedBlock().lastElementChild).toHaveTextContent("This cannot be undone.");
  });

  it("default focuses the confirm button with the primary style", () => {
    render(<ConfirmDialog {...base} onConfirm={() => {}} />);
    const confirm = screen.getByRole("button", { name: "Delete" });
    expect(confirm).toHaveFocus();
    expect(confirm).toHaveClass("bg-ink");
  });

  it("maps the legacy confirmVariant, and tone wins over it", () => {
    const { unmount } = render(<ConfirmDialog {...base} onConfirm={() => {}} confirmVariant="danger" />);
    expect(screen.getByRole("button", { name: "Delete" })).toHaveClass("bg-danger");
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    unmount();

    render(<ConfirmDialog {...base} onConfirm={() => {}} confirmVariant="danger" tone="default" />);
    expect(screen.getByRole("button", { name: "Delete" })).toHaveClass("bg-ink");
    expect(screen.getByRole("button", { name: "Delete" })).toHaveFocus();
  });

  it("focuses initialFocusRef over the tone default", () => {
    function WithField() {
      const ref = useRef<HTMLInputElement>(null);
      return (
        <ConfirmDialog {...base} onConfirm={() => {}} tone="danger" initialFocusRef={ref}>
          <input ref={ref} aria-label="Typed" />
        </ConfirmDialog>
      );
    }
    render(<WithField />);
    expect(screen.getByLabelText("Typed")).toHaveFocus();
  });
});

describe("ConfirmDialog typeToConfirm (Kit 4.4)", () => {
  it("enables confirm only when the trimmed input equals the value exactly", () => {
    const onConfirm = vi.fn();
    render(<ConfirmDialog {...base} onConfirm={onConfirm} typeToConfirm="Acme" />);
    const input = screen.getByLabelText("Type “Acme” to confirm");
    const confirm = screen.getByRole("button", { name: "Delete" });
    expect(confirm).toBeDisabled();

    fireEvent.change(input, { target: { value: "acme" } });
    expect(confirm).toBeDisabled();
    fireEvent.click(confirm);
    expect(onConfirm).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: " Acme " } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("compares against the trimmed value and shows it set apart in the label", () => {
    render(<ConfirmDialog {...base} onConfirm={() => {}} typeToConfirm=" Acme Studio " />);
    const input = screen.getByLabelText("Type “Acme Studio” to confirm");
    expect(input.closest("div")!.querySelector("strong")).toHaveTextContent("“Acme Studio”");
    fireEvent.change(input, { target: { value: "Acme Studio" } });
    expect(screen.getByRole("button", { name: "Delete" })).toBeEnabled();
  });

  it("opens a default-tone dialog with focus in the typing field", () => {
    render(<ConfirmDialog {...base} onConfirm={() => {}} typeToConfirm="Acme" />);
    expect(screen.getByLabelText("Type “Acme” to confirm")).toHaveFocus();
  });

  it("resets the typed value when the dialog reopens", () => {
    const { rerender } = render(<ConfirmDialog {...base} onConfirm={() => {}} typeToConfirm="Acme" />);
    fireEvent.change(screen.getByLabelText("Type “Acme” to confirm"), { target: { value: "Acme" } });
    rerender(<ConfirmDialog {...base} isOpen={false} onConfirm={() => {}} typeToConfirm="Acme" />);
    rerender(<ConfirmDialog {...base} onConfirm={() => {}} typeToConfirm="Acme" />);
    expect(screen.getByLabelText("Type “Acme” to confirm")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();
  });
});

describe("ConfirmDialog loading, children, confirmDisabled and error", () => {
  it("renders children between the described block and the actions", () => {
    render(
      <ConfirmDialog {...base} onConfirm={() => {}}>
        <label htmlFor="field">Field</label>
        <input id="field" />
      </ConfirmDialog>
    );
    expect(screen.getByLabelText("Field")).toBeInTheDocument();
  });

  it("keeps confirm disabled while confirmDisabled is true and Cancel enabled", () => {
    const onConfirm = vi.fn();
    const { rerender } = render(<ConfirmDialog {...base} onConfirm={onConfirm} confirmDisabled />);
    const confirm = screen.getByRole("button", { name: "Delete" });
    expect(confirm).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    fireEvent.click(confirm);
    expect(onConfirm).not.toHaveBeenCalled();

    rerender(<ConfirmDialog {...base} onConfirm={onConfirm} confirmDisabled={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("shows the loading label, ignores clicks and disables Cancel while busy", () => {
    const onConfirm = vi.fn();
    render(<ConfirmDialog {...base} onConfirm={onConfirm} isLoading loadingLabel="Deleting" />);
    const confirm = screen.getByRole("button", { name: "Deleting" });
    expect(confirm).toHaveAttribute("aria-busy", "true");
    expect(confirm).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(confirm);
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
  });

  it("cannot be dismissed with Esc, the backdrop or the X while loading, and can again after", () => {
    const onClose = vi.fn();
    const { rerender } = render(<ConfirmDialog {...base} onClose={onClose} onConfirm={() => {}} isLoading />);
    const dialog = screen.getByRole("dialog");
    const close = screen.getByRole("button", { name: "Close dialog" });
    expect(close).toBeDisabled();
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(dialog.querySelector('[aria-hidden="true"]') as HTMLElement);
    fireEvent.click(close);
    expect(onClose).not.toHaveBeenCalled();

    rerender(<ConfirmDialog {...base} onClose={onClose} onConfirm={() => {}} />);
    expect(screen.getByRole("button", { name: "Close dialog" })).toBeEnabled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("dialog").querySelector('[aria-hidden="true"]') as HTMLElement);
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
    expect(onClose).toHaveBeenCalledTimes(3);
  });

  it("uses the confirm label as the loading label by default", () => {
    render(<ConfirmDialog {...base} onConfirm={() => {}} isLoading />);
    expect(screen.getByRole("button", { name: "Delete" })).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByText("Please wait...")).not.toBeInTheDocument();
  });

  it("shows the error as an alert", () => {
    render(<ConfirmDialog {...base} onConfirm={() => {}} error="Could not delete." />);
    expect(screen.getByRole("alert")).toHaveTextContent("Could not delete.");
  });

  it("ConfirmModal is the same component with the action row contract", () => {
    render(<ConfirmModal {...base} onConfirm={() => {}} description="Sure?" />);
    const row = screen.getByRole("button", { name: "Delete" }).parentElement!;
    expect(row).toHaveAttribute("data-modal-actions");
    expect(row).toContainElement(screen.getByRole("button", { name: "Cancel" }));
  });
});
