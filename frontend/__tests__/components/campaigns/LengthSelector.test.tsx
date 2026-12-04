import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { LengthSelector } from "@/components/campaigns/LengthSelector";

describe("LengthSelector", () => {
  it("is a radio group named Target length with one radio per length", () => {
    render(<LengthSelector value="600-1000" onChange={vi.fn()} />);
    expect(screen.getByRole("radiogroup", { name: "Target length" })).toHaveClass("sm:grid-cols-3");
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    expect(screen.getByRole("radio", { name: "Quick read" })).toHaveAccessibleDescription(
      "300 to 500 words. Short update or news."
    );
    expect(screen.getByRole("radio", { name: "Standard" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "In depth" })).toBeInTheDocument();
  });

  it("checks the radio for the current value", () => {
    render(<LengthSelector value="1500-2500" onChange={vi.fn()} />);
    expect(screen.getByRole("radio", { name: "In depth" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Standard" })).toHaveAttribute("aria-checked", "false");
  });

  it("calls onChange with the clicked length", () => {
    const onChange = vi.fn();
    render(<LengthSelector value="600-1000" onChange={onChange} />);
    fireEvent.click(screen.getByRole("radio", { name: "Quick read" }));
    expect(onChange).toHaveBeenCalledWith("300-500");
  });

  it("moves focus with arrows without choosing", () => {
    const onChange = vi.fn();
    render(<LengthSelector value="600-1000" onChange={onChange} />);
    const standard = screen.getByRole("radio", { name: "Standard" });
    standard.focus();
    fireEvent.keyDown(standard, { key: "ArrowRight" });
    expect(screen.getByRole("radio", { name: "In depth" })).toHaveFocus();
    expect(onChange).not.toHaveBeenCalled();
  });

  it("says TL;DR and FAQ are omitted only at 300 to 500 words", () => {
    const { rerender } = render(<LengthSelector value="600-1000" onChange={vi.fn()} />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    rerender(<LengthSelector value="300-500" onChange={vi.fn()} />);
    expect(screen.getByRole("status")).toHaveTextContent("TL;DR and FAQ sections are omitted at this length.");
  });
});
