import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { TemplateSelector } from "@/components/campaigns/TemplateSelector";

describe("TemplateSelector", () => {
  it("is a radio group named Article structure with one radio per template", () => {
    render(<TemplateSelector value="standard" onChange={vi.fn()} />);
    expect(screen.getByRole("radiogroup", { name: "Article structure" })).toHaveClass("sm:grid-cols-2");
    for (const name of ["Standard", "How-to guide", "Listicle", "Thought leadership"]) {
      expect(screen.getByRole("radio", { name })).toBeInTheDocument();
    }
  });

  it("checks the radio for the current value", () => {
    render(<TemplateSelector value="listicle" onChange={vi.fn()} />);
    expect(screen.getByRole("radio", { name: "Listicle" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Standard" })).toHaveAttribute("aria-checked", "false");
  });

  it("calls onChange with the clicked template", () => {
    const onChange = vi.fn();
    render(<TemplateSelector value="standard" onChange={onChange} />);
    fireEvent.click(screen.getByRole("radio", { name: "How-to guide" }));
    expect(onChange).toHaveBeenCalledWith("how-to");
  });

  it("shows the structure outline as the option tooltip and reads it as the description", () => {
    render(<TemplateSelector value="standard" onChange={vi.fn()} />);
    const howTo = screen.getByRole("radio", { name: "How-to guide" });
    expect(howTo).toHaveAccessibleDescription(
      "Step-by-step instructional Structure: TL;DR, What you will need, Steps 1 to 5, Common mistakes, FAQ, Wrap-up."
    );
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    fireEvent.focus(howTo);
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Structure: TL;DR, What you will need, Steps 1 to 5, Common mistakes, FAQ, Wrap-up."
    );
    fireEvent.keyDown(howTo, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });
});
