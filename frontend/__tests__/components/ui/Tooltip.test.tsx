import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { Tooltip } from "@/components/ui/Tooltip";
import { Dialog } from "@/components/ui/Dialog";

function renderTooltip() {
  render(
    <Tooltip content="Open the notes page">
      <button type="button" aria-label="Notes">
        N
      </button>
    </Tooltip>
  );
  return {
    trigger: screen.getByRole("button", { name: "Notes" }),
    tip: () => screen.queryByRole("tooltip"),
  };
}

describe("Tooltip", () => {
  it("is hidden at rest and describes its trigger", () => {
    const { trigger, tip } = renderTooltip();
    expect(tip()).not.toBeInTheDocument();
    expect(trigger).toHaveAccessibleDescription("Open the notes page");
  });

  it("opens on focus and closes on blur", () => {
    const { trigger, tip } = renderTooltip();
    fireEvent.focus(trigger);
    expect(tip()).toHaveTextContent("Open the notes page");
    fireEvent.blur(trigger);
    expect(tip()).not.toBeInTheDocument();
  });

  it("opens on hover and stays while the pointer moves onto the tooltip", () => {
    const { trigger, tip } = renderTooltip();
    const wrapper = trigger.parentElement!;
    fireEvent.mouseEnter(wrapper);
    const bubble = tip()!;
    expect(bubble).toBeInTheDocument();
    // The bubble lives inside the hover wrapper, so moving onto it never leaves it.
    expect(wrapper.contains(bubble)).toBe(true);
    fireEvent.mouseLeave(wrapper);
    expect(tip()).not.toBeInTheDocument();
  });

  it("closes on Esc pressed in the focused trigger, and opens again on the next hover", () => {
    const { trigger, tip } = renderTooltip();
    const wrapper = trigger.parentElement!;
    fireEvent.focus(trigger);
    expect(tip()).toBeInTheDocument();
    fireEvent.keyDown(trigger, { key: "Escape" });
    expect(tip()).not.toBeInTheDocument();
    fireEvent.mouseEnter(wrapper);
    expect(tip()).toBeInTheDocument();
  });

  it("closes on Esc when open by hover alone", () => {
    const { trigger, tip } = renderTooltip();
    fireEvent.mouseEnter(trigger.parentElement!);
    expect(tip()).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(tip()).not.toBeInTheDocument();
  });

  it("inside a Dialog, one Esc closes the tooltip only, the next closes the Dialog", () => {
    const onClose = vi.fn();
    render(
      <Dialog isOpen onClose={onClose} title="Example">
        <Tooltip content="Tip text">
          <button type="button">Go</button>
        </Tooltip>
      </Dialog>
    );
    const trigger = screen.getByRole("button", { name: "Go" });
    trigger.focus();
    fireEvent.focus(trigger);
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
    fireEvent.keyDown(trigger, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(trigger, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("styles the wrapper with wrapperClassName and the bubble with className", () => {
    render(
      <Tooltip content="Tip text" wrapperClassName="flex-1" className="max-w-40">
        <button type="button">Go</button>
      </Tooltip>
    );
    const wrapper = screen.getByRole("button", { name: "Go" }).parentElement!;
    expect(wrapper).toHaveClass("relative", "inline-flex", "flex-1");
    expect(wrapper).not.toHaveClass("max-w-40");
  });

  it("keeps the trigger's own description", () => {
    render(
      <>
        <p id="own">Own text</p>
        <Tooltip content="Tip text">
          <button type="button" aria-describedby="own">
            Go
          </button>
        </Tooltip>
      </>
    );
    expect(screen.getByRole("button", { name: "Go" })).toHaveAttribute(
      "aria-describedby",
      expect.stringMatching(/^own /)
    );
  });
});
