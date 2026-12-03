import { describe, it, expect, vi } from "vitest";
import { useRef } from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { ConfirmModal } from "@/components/ui/ConfirmModal";

const base = {
  isOpen: true,
  onClose: () => {},
  title: "Delete?",
  description: "Sure?",
  confirmLabel: "Delete",
};

describe("ConfirmModal children, confirmDisabled, loadingLabel and initialFocusRef", () => {
  it("renders children between the description and the actions", () => {
    render(
      <ConfirmModal {...base} onConfirm={() => {}}>
        <label htmlFor="field">Field</label>
        <input id="field" />
      </ConfirmModal>
    );
    expect(screen.getByLabelText("Field")).toBeInTheDocument();
  });

  it("keeps confirm disabled while confirmDisabled is true and Cancel enabled", () => {
    const onConfirm = vi.fn();
    const { rerender } = render(<ConfirmModal {...base} onConfirm={onConfirm} confirmDisabled />);
    const confirm = screen.getByRole("button", { name: "Delete" });
    expect(confirm).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    fireEvent.click(confirm);
    expect(onConfirm).not.toHaveBeenCalled();

    rerender(<ConfirmModal {...base} onConfirm={onConfirm} confirmDisabled={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("shows the loading label while busy", () => {
    render(<ConfirmModal {...base} onConfirm={() => {}} isLoading loadingLabel="Deleting..." />);
    expect(screen.getByRole("button", { name: "Deleting..." })).toBeDisabled();
  });

  it("keeps the previous loading text by default", () => {
    render(<ConfirmModal {...base} onConfirm={() => {}} isLoading />);
    expect(screen.getByRole("button", { name: "Please wait..." })).toBeInTheDocument();
  });

  it("focuses initialFocusRef when given, else the confirm button", () => {
    function WithField() {
      const ref = useRef<HTMLInputElement>(null);
      return (
        <ConfirmModal {...base} onConfirm={() => {}} initialFocusRef={ref}>
          <input ref={ref} aria-label="Typed" />
        </ConfirmModal>
      );
    }
    const { unmount } = render(<WithField />);
    expect(screen.getByLabelText("Typed")).toHaveFocus();
    unmount();

    render(<ConfirmModal {...base} onConfirm={() => {}} />);
    expect(screen.getByRole("button", { name: "Delete" })).toHaveFocus();
  });
});
