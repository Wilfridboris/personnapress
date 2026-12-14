import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import AuthLayout from "@/app/(auth)/layout";
import OnboardingLayout from "@/app/onboarding/layout";

// Batch 15 browser pass: sign-in, sign-up and onboarding pages live outside
// the AppShell, so these layouts must give screen readers the main landmark.
describe("layout main landmarks (WCAG 1.3.1)", () => {
  it("wraps auth pages in a single main landmark", () => {
    render(
      <AuthLayout>
        <h1>Log in</h1>
      </AuthLayout>,
    );
    const main = screen.getByRole("main");
    expect(main).toContainElement(screen.getByRole("heading", { name: "Log in" }));
    expect(screen.getAllByRole("main")).toHaveLength(1);
  });

  it("wraps onboarding in a single main landmark", () => {
    render(
      <OnboardingLayout>
        <h1>Who are you writing for?</h1>
      </OnboardingLayout>,
    );
    const main = screen.getByRole("main");
    expect(main).toContainElement(screen.getByRole("heading", { name: "Who are you writing for?" }));
    expect(screen.getAllByRole("main")).toHaveLength(1);
  });
});
