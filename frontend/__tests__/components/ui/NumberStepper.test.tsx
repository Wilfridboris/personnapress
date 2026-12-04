import { describe, it, expect, vi } from "vitest";
import { useState, type FormEvent } from "react";
import { render, screen, fireEvent, createEvent } from "@testing-library/react";
import { NumberStepper } from "@/components/ui/NumberStepper";

function Controlled({ initial = 3, max = 14, onChange }: { initial?: number; max?: number; onChange?: (v: number) => void }) {
  const [value, setValue] = useState(initial);
  return (
    <NumberStepper
      label="X posts per week"
      thing="X posts"
      value={value}
      min={1}
      max={max}
      onChange={(v) => {
        setValue(v);
        onChange?.(v);
      }}
    />
  );
}

describe("NumberStepper", () => {
  it("is a labelled numeric input with the range as its hint", () => {
    render(<Controlled />);
    const input = screen.getByRole("spinbutton", { name: "X posts per week" });
    expect(input).toHaveAttribute("type", "number");
    expect(input).toHaveAttribute("inputmode", "numeric");
    expect(input).toHaveAttribute("min", "1");
    expect(input).toHaveAttribute("max", "14");
    expect(input).toHaveAccessibleDescription("1 to 14");
    expect(screen.getByText("1 to 14")).toBeVisible();
  });

  it("names the buttons by the thing counted, at 44x44", () => {
    render(<Controlled />);
    const fewer = screen.getByRole("button", { name: "Fewer X posts" });
    const more = screen.getByRole("button", { name: "More X posts" });
    expect(fewer).toHaveClass("size-11");
    expect(more).toHaveClass("size-11");
    fireEvent.click(more);
    expect(screen.getByRole("spinbutton")).toHaveValue(4);
    fireEvent.click(fewer);
    fireEvent.click(fewer);
    expect(screen.getByRole("spinbutton")).toHaveValue(2);
  });

  it("keeps a limit button focusable with aria-disabled, and ignores presses", () => {
    const onChange = vi.fn();
    render(<Controlled initial={13} onChange={onChange} />);
    const more = screen.getByRole("button", { name: "More X posts" });
    more.focus();
    fireEvent.click(more);
    expect(onChange).toHaveBeenLastCalledWith(14);
    expect(more).not.toBeDisabled();
    expect(more).toHaveAttribute("aria-disabled", "true");
    expect(more).toHaveFocus();
    fireEvent.click(more);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("spinbutton")).toHaveValue(14);
    expect(screen.getByRole("button", { name: "Fewer X posts" })).not.toHaveAttribute("aria-disabled");
  });

  it("marks Fewer aria-disabled at the minimum", () => {
    render(<Controlled initial={1} />);
    expect(screen.getByRole("button", { name: "Fewer X posts" })).toHaveAttribute("aria-disabled", "true");
  });

  it("announces the new value politely after a press", () => {
    render(<Controlled initial={3} />);
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent("");
    fireEvent.click(screen.getByRole("button", { name: "More X posts" }));
    expect(status).toHaveTextContent("4 X posts");
  });

  it("applies a typed value only on blur, not on each keystroke", () => {
    const onChange = vi.fn();
    render(<Controlled onChange={onChange} />);
    const input = screen.getByRole("spinbutton");
    fireEvent.change(input, { target: { value: "1" } });
    fireEvent.change(input, { target: { value: "12" } });
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.blur(input);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith(12);
  });

  it("clamps a typed value past the maximum on blur and announces it", () => {
    const onChange = vi.fn();
    render(<Controlled initial={5} onChange={onChange} />);
    const input = screen.getByRole("spinbutton");
    fireEvent.change(input, { target: { value: "20" } });
    fireEvent.blur(input);
    expect(onChange).toHaveBeenCalledWith(14);
    expect(input).toHaveValue(14);
    expect(screen.getByRole("status")).toHaveTextContent("Set to 14, the most allowed.");
    expect(screen.getByRole("button", { name: "More X posts" })).toHaveAttribute("aria-disabled", "true");
  });

  it("clamps a typed value under the minimum and restores an empty input on blur", () => {
    const onChange = vi.fn();
    render(<Controlled initial={5} onChange={onChange} />);
    const input = screen.getByRole("spinbutton");
    fireEvent.change(input, { target: { value: "0" } });
    fireEvent.blur(input);
    expect(onChange).toHaveBeenLastCalledWith(1);
    expect(input).toHaveValue(1);
    expect(screen.getByRole("status")).toHaveTextContent("Set to 1, the fewest allowed.");
    fireEvent.change(input, { target: { value: "" } });
    fireEvent.blur(input);
    expect(input).toHaveValue(1);
  });

  it("commits on Enter without submitting a surrounding form", () => {
    const onSubmit = vi.fn((e: FormEvent) => e.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <Controlled initial={5} />
      </form>
    );
    const input = screen.getByRole("spinbutton");
    fireEvent.change(input, { target: { value: "30" } });
    const event = createEvent.keyDown(input, { key: "Enter" });
    fireEvent(input, event);
    expect(event.defaultPrevented).toBe(true);
    expect(input).toHaveValue(14);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("shows a value changed from outside while nothing is being typed", () => {
    const { rerender } = render(
      <NumberStepper label="X posts per week" thing="X posts" value={3} min={1} max={14} onChange={() => {}} />
    );
    rerender(<NumberStepper label="X posts per week" thing="X posts" value={9} min={1} max={14} onChange={() => {}} />);
    expect(screen.getByRole("spinbutton")).toHaveValue(9);
  });
});
