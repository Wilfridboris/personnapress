import { describe, it, expect, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Star } from "lucide-react";

import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import * as ui from "@/components/ui";

type Size = "s" | "m" | "l";

const OPTIONS: ChoiceOption<Size>[] = [
  { value: "s", label: "Small" },
  { value: "m", label: "Medium", hint: "Most people pick this." },
  { value: "l", label: "Large", disabledReason: "Large is on the Growth plan." },
];

function renderGroup(props: Partial<React.ComponentProps<typeof ChoiceGroup<Size>>> = {}) {
  const onChange = vi.fn();
  render(
    <>
      <ChoiceGroup<Size> label="Size" options={OPTIONS} value="s" onChange={onChange} {...(props as object)} />
      <button type="button">Outside</button>
    </>
  );
  return { onChange };
}

describe("ChoiceGroup", () => {
  it("is exported from the kit index", () => {
    expect(ui.ChoiceGroup).toBe(ChoiceGroup);
  });

  it("is a radiogroup named by its visible label", () => {
    renderGroup();
    const group = screen.getByRole("radiogroup", { name: "Size" });
    const label = screen.getByText("Size");
    expect(group).toHaveAttribute("aria-labelledby", label.id);
    expect(screen.getAllByRole("radio")).toHaveLength(3);
  });

  it("adds a hidden suffix to the accessible name only", () => {
    renderGroup({ labelSuffix: "for Instagram" });
    expect(screen.getByRole("radiogroup", { name: "Size for Instagram" })).toBeInTheDocument();
    expect(screen.getByText("for Instagram")).toHaveClass("sr-only");
  });

  it("marks the chosen option with aria-checked and the highlighter fill", () => {
    renderGroup({ value: "m" });
    const medium = screen.getByRole("radio", { name: "Medium" });
    expect(medium).toHaveAttribute("aria-checked", "true");
    expect(medium).toHaveClass("border-ink", "bg-highlighter");
    expect(screen.getByRole("radio", { name: "Small" })).toHaveAttribute("aria-checked", "false");
  });

  it("keeps the hint out of the name and reads it as the description", () => {
    renderGroup();
    const medium = screen.getByRole("radio", { name: "Medium" });
    expect(medium).toHaveAccessibleDescription("Most people pick this.");
    expect(screen.getByRole("radio", { name: "Small" })).not.toHaveAttribute("aria-describedby");
  });

  it("reads the badge with the option", () => {
    render(
      <ChoiceGroup
        label="Size"
        options={[{ value: "a", label: "A", badge: "New", icon: Star }]}
        value={null}
        onChange={vi.fn()}
      />
    );
    expect(screen.getByRole("radio", { name: "A" })).toHaveAccessibleDescription("New");
  });

  it("uses a roving tabindex on the chosen option", () => {
    renderGroup({ value: "m" });
    expect(screen.getByRole("radio", { name: "Medium" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("radio", { name: "Small" })).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("radio", { name: "Large" })).toHaveAttribute("tabindex", "-1");
  });

  it("puts the tab stop on the first option when nothing is chosen", () => {
    renderGroup({ value: null });
    expect(screen.getByRole("radio", { name: "Small" })).toHaveAttribute("tabindex", "0");
  });

  it("moves focus with the arrow keys, wrapping, without calling onChange", () => {
    const { onChange } = renderGroup();
    const small = screen.getByRole("radio", { name: "Small" });
    const medium = screen.getByRole("radio", { name: "Medium" });
    const large = screen.getByRole("radio", { name: "Large" });
    small.focus();
    fireEvent.keyDown(small, { key: "ArrowRight" });
    expect(medium).toHaveFocus();
    fireEvent.keyDown(medium, { key: "ArrowDown" });
    expect(large).toHaveFocus();
    fireEvent.keyDown(large, { key: "ArrowRight" });
    expect(small).toHaveFocus();
    fireEvent.keyDown(small, { key: "ArrowLeft" });
    expect(large).toHaveFocus();
    fireEvent.keyDown(large, { key: "ArrowUp" });
    expect(medium).toHaveFocus();
    expect(onChange).not.toHaveBeenCalled();
    expect(medium).toHaveAttribute("tabindex", "0");
    expect(small).toHaveAttribute("aria-checked", "true");
  });

  it("chooses on Enter, Space or click, once per action (value is controlled)", () => {
    const { onChange } = renderGroup();
    const medium = screen.getByRole("radio", { name: "Medium" });
    // The default is prevented, so the native button click does not choose again.
    expect(fireEvent.keyDown(medium, { key: "Enter" })).toBe(false);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(fireEvent.keyDown(medium, { key: " " })).toBe(false);
    expect(onChange).toHaveBeenCalledTimes(2);
    fireEvent.click(medium);
    expect(onChange).toHaveBeenCalledTimes(3);
    expect(onChange).toHaveBeenLastCalledWith("m");
  });

  it("does not call onChange when the chosen option is activated again", () => {
    const { onChange } = renderGroup({ value: "m" });
    const medium = screen.getByRole("radio", { name: "Medium" });
    fireEvent.keyDown(medium, { key: "Enter" });
    fireEvent.keyDown(medium, { key: " " });
    fireEvent.click(medium);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("returns the tab stop to the chosen option when focus leaves the group", () => {
    renderGroup();
    const small = screen.getByRole("radio", { name: "Small" });
    small.focus();
    fireEvent.keyDown(small, { key: "ArrowRight" });
    expect(screen.getByRole("radio", { name: "Medium" })).toHaveAttribute("tabindex", "0");
    act(() => screen.getByRole("button", { name: "Outside" }).focus());
    expect(small).toHaveAttribute("tabindex", "0");
  });

  it("keeps an option with a disabledReason reachable but not choosable, reason in text", () => {
    const { onChange } = renderGroup();
    const large = screen.getByRole("radio", { name: "Large" });
    expect(large).not.toBeDisabled();
    expect(large).toHaveAttribute("aria-disabled", "true");
    expect(large).toHaveAccessibleDescription("Large is on the Growth plan.");
    expect(screen.getByText("Large is on the Growth plan.")).toBeVisible();
    expect(screen.getByText("Large").parentElement).toHaveClass("opacity-40");
    fireEvent.click(large);
    fireEvent.keyDown(large, { key: "Enter" });
    expect(onChange).not.toHaveBeenCalled();
  });

  it("disables the whole group but keeps it focusable and reads its reason on every option", () => {
    const { onChange } = renderGroup({ disabled: true, disabledReason: "Locked while the video is processing." });
    const group = screen.getByRole("radiogroup", { name: "Size" });
    expect(group).toHaveAccessibleDescription("Locked while the video is processing.");
    const small = screen.getByRole("radio", { name: "Small" });
    const medium = screen.getByRole("radio", { name: "Medium" });
    expect(small).not.toBeDisabled();
    expect(small).toHaveAttribute("aria-disabled", "true");
    expect(small).toHaveAttribute("tabindex", "0");
    expect(small).toHaveAccessibleDescription("Locked while the video is processing.");
    expect(medium).toHaveAccessibleDescription(/Locked while the video is processing\./);
    expect(medium).toHaveClass("opacity-40");
    small.focus();
    fireEvent.keyDown(small, { key: "ArrowRight" });
    expect(medium).toHaveFocus();
    fireEvent.keyDown(medium, { key: "Enter" });
    fireEvent.click(medium);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("keeps focus on the chosen option when the group becomes disabled", () => {
    const onChange = vi.fn();
    const { rerender } = render(<ChoiceGroup<Size> label="Size" options={OPTIONS} value="s" onChange={onChange} />);
    const medium = screen.getByRole("radio", { name: "Medium" });
    act(() => medium.focus());
    fireEvent.keyDown(medium, { key: "Enter" });
    rerender(
      <ChoiceGroup<Size> label="Size" options={OPTIONS} value="m" onChange={onChange} disabled disabledReason="Saving." />
    );
    expect(medium).toHaveFocus();
    expect(medium).toHaveAccessibleDescription(/Saving\./);
  });

  it("reads instructions only while enabled", () => {
    const { unmount } = render(
      <ChoiceGroup label="Size" options={OPTIONS} value="s" onChange={vi.fn()} instructions="Use the arrow keys." />
    );
    expect(screen.getByRole("radiogroup")).toHaveAccessibleDescription("Use the arrow keys.");
    unmount();
    render(
      <ChoiceGroup label="Size" options={OPTIONS} value="s" onChange={vi.fn()} instructions="Use the arrow keys." disabled />
    );
    expect(screen.queryByText("Use the arrow keys.")).not.toBeInTheDocument();
  });

  it("shows the description under the options and reads it with the group", () => {
    renderGroup({ description: "Only people with the link can watch it.", instructions: "Use the arrow keys." });
    expect(screen.getByText("Only people with the link can watch it.")).toBeVisible();
    expect(screen.getByRole("radiogroup")).toHaveAccessibleDescription(
      "Only people with the link can watch it. Use the arrow keys.",
    );
  });

  it("lays options out in one row when segmented", () => {
    renderGroup({ layout: "segmented" });
    expect(screen.getByRole("radiogroup")).toHaveClass("flex", "flex-wrap");
  });

  it.each([
    [1, ["grid-cols-1"]],
    [2, ["grid-cols-1", "sm:grid-cols-2"]],
    [3, ["grid-cols-1", "sm:grid-cols-3"]],
  ] as const)("lays cards out in %i column(s) from sm up", (columns, classes) => {
    renderGroup({ columns });
    expect(screen.getByRole("radiogroup")).toHaveClass("grid", ...classes);
  });

  it("stretches a tooltip option like the others in segmented layout", () => {
    render(
      <ChoiceGroup
        label="Size"
        layout="segmented"
        options={[
          { value: "a", label: "A", tooltip: "More about A." },
          { value: "b", label: "B" },
        ]}
        value="a"
        onChange={vi.fn()}
      />
    );
    const wrapA = screen.getByRole("radio", { name: "A" }).parentElement;
    const wrapB = screen.getByRole("radio", { name: "B" }).parentElement;
    expect(wrapA).toHaveClass("flex-1");
    expect(wrapB).toHaveClass("flex-1");
  });

  it("accepts a ready element as the icon and hides it from assistive technology", () => {
    render(
      <ChoiceGroup
        label="Page"
        options={[{ value: "a", label: "Acme", icon: <svg data-testid="mark" /> }]}
        value={null}
        onChange={vi.fn()}
      />
    );
    const mark = screen.getByTestId("mark");
    expect(mark.closest("[aria-hidden='true']")).not.toBeNull();
    expect(screen.getByRole("radio", { name: "Acme" })).toBeInTheDocument();
  });

  it("shows a tooltip on focus for options that have one", () => {
    render(
      <ChoiceGroup
        label="Structure"
        options={[{ value: "a", label: "Standard", tooltip: "Structure: TL;DR, FAQ." }]}
        value="a"
        onChange={vi.fn()}
      />
    );
    const option = screen.getByRole("radio", { name: "Standard" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    fireEvent.focus(option);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Structure: TL;DR, FAQ.");
    expect(option).toHaveAccessibleDescription("Structure: TL;DR, FAQ.");
  });

  describe("multiple", () => {
    function renderMultiple(value: Size[] = ["s"]) {
      const onChange = vi.fn();
      render(<ChoiceGroup<Size> multiple label="Sizes" options={OPTIONS} value={value} onChange={onChange} />);
      return { onChange };
    }

    it("renders a labelled checkbox group where every option is a tab stop", () => {
      renderMultiple();
      expect(screen.getByRole("group", { name: "Sizes" })).toBeInTheDocument();
      const boxes = screen.getAllByRole("checkbox");
      expect(boxes).toHaveLength(3);
      for (const box of boxes) expect(box).not.toHaveAttribute("tabindex");
      expect(screen.getByRole("checkbox", { name: "Small" })).toBeChecked();
      expect(screen.getByRole("checkbox", { name: "Medium" })).not.toBeChecked();
    });

    it("toggles options on click and leaves disabled ones alone", () => {
      const { onChange } = renderMultiple(["s"]);
      fireEvent.click(screen.getByRole("checkbox", { name: "Medium" }));
      expect(onChange).toHaveBeenLastCalledWith(["s", "m"]);
      fireEvent.click(screen.getByRole("checkbox", { name: "Small" }));
      expect(onChange).toHaveBeenLastCalledWith([]);
      fireEvent.click(screen.getByRole("checkbox", { name: "Large" }));
      expect(onChange).toHaveBeenCalledTimes(2);
    });

    it("lets a ticked option with a disabledReason be unticked, but not ticked again", () => {
      const onChange = vi.fn();
      const { rerender } = render(
        <ChoiceGroup<Size> multiple label="Sizes" options={OPTIONS} value={["s", "l"]} onChange={onChange} />
      );
      const large = screen.getByRole("checkbox", { name: "Large" });
      expect(large).toBeChecked();
      fireEvent.click(large);
      expect(onChange).toHaveBeenLastCalledWith(["s"]);
      rerender(<ChoiceGroup<Size> multiple label="Sizes" options={OPTIONS} value={["s"]} onChange={onChange} />);
      fireEvent.click(screen.getByRole("checkbox", { name: "Large" }));
      expect(onChange).toHaveBeenCalledTimes(1);
    });

    it("does not toggle anything while the group is disabled", () => {
      const onChange = vi.fn();
      render(<ChoiceGroup<Size> multiple label="Sizes" options={OPTIONS} value={["s"]} onChange={onChange} disabled />);
      const small = screen.getByRole("checkbox", { name: "Small" });
      expect(small).toHaveAttribute("aria-disabled", "true");
      fireEvent.click(small);
      expect(onChange).not.toHaveBeenCalled();
    });

    it("does not move focus with the arrow keys", () => {
      renderMultiple();
      const small = screen.getByRole("checkbox", { name: "Small" });
      small.focus();
      fireEvent.keyDown(small, { key: "ArrowRight" });
      expect(small).toHaveFocus();
    });
  });

  it("contains no em-dash, double-dash or exclamation mark in its own copy", () => {
    const { container } = render(
      <ChoiceGroup label="Size" options={OPTIONS} value="s" onChange={vi.fn()} disabled disabledReason="Locked." />
    );
    const text = container.textContent ?? "";
    expect(text).not.toContain("—");
    expect(text).not.toContain("--");
    expect(text).not.toContain("!");
  });
});
