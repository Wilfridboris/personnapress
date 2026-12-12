import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { StepActions } from "@/components/onboarding/StepActions";
import { SkipLink } from "@/components/onboarding/SkipLink";

describe("StepActions", () => {
  it("shows only Finish later on step 1", () => {
    render(<StepActions onFinishLater={vi.fn()} />);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Finish later"]);
  });

  it("shows Back, Skip this step and Finish later and calls each", () => {
    const onBack = vi.fn();
    const onSkip = vi.fn();
    const onFinishLater = vi.fn();
    render(<StepActions onBack={onBack} onSkip={onSkip} onFinishLater={onFinishLater} />);

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    fireEvent.click(screen.getByRole("button", { name: "Skip this step" }));
    fireEvent.click(screen.getByRole("button", { name: "Finish later" }));
    expect(onBack).toHaveBeenCalledOnce();
    expect(onSkip).toHaveBeenCalledOnce();
    expect(onFinishLater).toHaveBeenCalledOnce();
  });

  it("keeps Finish later focusable but inert while finishing", () => {
    const onFinishLater = vi.fn();
    render(<StepActions onSkip={vi.fn()} onFinishLater={onFinishLater} finishing />);
    const finish = screen.getByRole("button", { name: "Finish later" });
    expect(finish).toHaveAttribute("aria-disabled", "true");
    expect(finish).toHaveAttribute("aria-busy", "true");
    expect(finish).not.toBeDisabled();
    fireEvent.click(finish);
    expect(onFinishLater).not.toHaveBeenCalled();
    // Skip this step is not affected.
    expect(screen.getByRole("button", { name: "Skip this step" })).not.toHaveAttribute("aria-disabled");
  });
});

describe("SkipLink", () => {
  it("calls onClick when not busy", () => {
    const onClick = vi.fn();
    render(<SkipLink onClick={onClick}>Finish later</SkipLink>);
    const button = screen.getByRole("button", { name: "Finish later" });
    expect(button).not.toHaveAttribute("aria-disabled");
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("ignores clicks while busy and says so", () => {
    const onClick = vi.fn();
    render(
      <SkipLink onClick={onClick} busy>
        Finish later
      </SkipLink>
    );
    const button = screen.getByRole("button", { name: "Finish later" });
    expect(button).toHaveAttribute("aria-disabled", "true");
    expect(button).toHaveAttribute("aria-busy", "true");
    fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });
});
