import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import PricingPage from "@/app/(public)/pricing/page";
import { COMPARISON_ROWS, PLANS, PUBLISHING_LINE, TRIAL_DAYS, planLimitLines } from "@/components/marketing/plans.data";

describe("Pricing page renders from plans.data", () => {
  it("shows each plan's price, description and limits", () => {
    render(<PricingPage />);
    for (const plan of PLANS) {
      const heading = screen.getByRole("heading", { level: 2, name: new RegExp(`^${plan.name}`) });
      const card = heading.closest("article") as HTMLElement;
      expect(card.textContent).toContain(`$${plan.price}`);
      expect(card.textContent).toContain(plan.description);
      for (const line of planLimitLines(plan)) expect(card.textContent).toContain(line);
    }
  });

  it("compares plans with the shared rows and no stale ones", () => {
    const { container } = render(<PricingPage />);
    const table = screen.getByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.querySelector("td")?.textContent)).toEqual(COMPARISON_ROWS.map((r) => r.label));
    expect(table.textContent).toContain(PUBLISHING_LINE);
    expect(container.textContent).not.toMatch(/Priority support|X and LinkedIn|WordPress publishing/);
  });

  it("lists the same offers in JSON-LD", () => {
    const { container } = render(<PricingPage />);
    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent!);
    expect(ld.offers.map((o: { name: string; price: string }) => [o.name, o.price])).toEqual(
      PLANS.map((p) => [p.name, String(p.price)]),
    );
    for (const [i, plan] of PLANS.entries()) {
      expect(ld.offers[i].priceSpecification).toEqual({
        "@type": "UnitPriceSpecification",
        price: String(plan.price),
        priceCurrency: "USD",
        unitCode: "MON",
      });
    }
  });

  it("states the trial length from plans.data", () => {
    const { container } = render(<PricingPage />);
    expect(container.textContent).toContain(`free ${TRIAL_DAYS}-day trial`);
    expect(container.textContent).not.toMatch(/All plans start with/);
  });

  it("sends every CTA to /register", () => {
    render(<PricingPage />);
    for (const link of screen.getAllByRole("link", { name: /start free trial/i })) {
      expect(link).toHaveAttribute("href", "/register");
    }
  });
});
