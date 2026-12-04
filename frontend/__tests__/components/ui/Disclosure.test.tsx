import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { Disclosure, DisclosureButton, DisclosurePanel } from "@/components/ui/Disclosure";

describe("Disclosure", () => {
  it("wires aria-expanded and aria-controls, keeps one name, and hides the closed panel", () => {
    render(
      <Disclosure label="Tips for better results">
        <p>Start with a number.</p>
      </Disclosure>
    );
    const button = screen.getByRole("button", { name: "Tips for better results" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    const panel = document.getElementById(button.getAttribute("aria-controls")!)!;
    expect(panel).toHaveAttribute("hidden");
    expect(screen.getByText("Start with a number.")).not.toBeVisible();

    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    // The state is in aria-expanded; the name stays the same.
    expect(button).toHaveAccessibleName("Tips for better results");
    expect(panel).not.toHaveAttribute("hidden");
    expect(screen.getByText("Start with a number.")).toBeVisible();
  });

  it("rotates the chevron 180 degrees when open, behind motion-safe", () => {
    render(
      <Disclosure label="More" defaultOpen>
        <p>Body</p>
      </Disclosure>
    );
    const icon = screen.getByRole("button", { name: "More" }).querySelector("svg")!;
    expect(icon).toHaveAttribute("aria-hidden", "true");
    expect(icon).toHaveClass("rotate-180", "motion-safe:duration-150");
  });

  it("reports changes when controlled", () => {
    const onOpenChange = vi.fn();
    render(
      <Disclosure label="More" open={false} onOpenChange={onOpenChange}>
        <p>Body</p>
      </Disclosure>
    );
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(onOpenChange).toHaveBeenCalledWith(true);
    // Controlled: stays closed until the parent says otherwise.
    expect(screen.getByRole("button", { name: "More" })).toHaveAttribute("aria-expanded", "false");
  });

  it("splits into a 44px icon-only button and a separate panel", () => {
    const onOpenChange = vi.fn();
    render(
      <>
        <DisclosureButton iconOnly aria-label="Plan settings" open controls="panel" onOpenChange={onOpenChange} />
        <DisclosurePanel id="panel" open>
          Settings
        </DisclosurePanel>
      </>
    );
    const button = screen.getByRole("button", { name: "Plan settings" });
    expect(button).toHaveClass("min-h-11", "min-w-11");
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(button).toHaveAttribute("aria-controls", "panel");
    fireEvent.click(button);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});
