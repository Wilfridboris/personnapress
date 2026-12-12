import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { ProgressIndicator } from "@/components/onboarding/ProgressIndicator";

describe("ProgressIndicator (s35)", () => {
  it("says which step of four in text and names every step", () => {
    render(<ProgressIndicator step={2} />);
    const nav = screen.getByRole("navigation", { name: "Onboarding progress" });
    expect(nav).toHaveTextContent("2 of 4");
    for (const name of ["Client", "Brand voice", "Notes", "Connect"]) {
      expect(screen.getByText(name)).toBeInTheDocument();
    }
  });

  it("marks only the current step name with aria-current=step", () => {
    render(<ProgressIndicator step={3} />);
    const current = screen.getAllByRole("listitem").filter((li) => li.getAttribute("aria-current") === "step");
    expect(current).toHaveLength(1);
    expect(current[0]).toHaveTextContent("Notes");
  });

  it("marks finished steps as done for screen readers", () => {
    render(<ProgressIndicator step={3} />);
    expect(screen.getByText("Client").closest("li")).toHaveTextContent("Done: Client");
    expect(screen.getByText("Connect").closest("li")).not.toHaveTextContent("Done");
  });

  it("wraps on narrow screens instead of overflowing", () => {
    render(<ProgressIndicator step={1} />);
    const list = screen.getByRole("navigation", { name: "Onboarding progress" }).querySelector("ol")!;
    expect(list).toHaveClass("flex-wrap");
  });
});

describe("ProgressIndicator accessible step name (s35 review)", () => {
  it("shows 2 of 4 and reads Step 2 of 4: Brand voice", () => {
    render(<ProgressIndicator step={2} />);
    expect(screen.getByText("2 of 4")).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByText("Step 2 of 4: Brand voice")).toHaveClass("sr-only");
  });
});
