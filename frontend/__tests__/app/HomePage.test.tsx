import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { expectNoSeriousViolations } from "../a11y/axe";
import { A11Y_TIMEOUT } from "../a11y/timeouts";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

import Home, { metadata } from "@/app/page";
import { HOME_FAQ, HOME_FEATURE_LIST } from "@/components/marketing/home/home.data";
import {
  HIGHEST_PRICE,
  LOWEST_PRICE,
  PLANS,
  PUBLISHING_LINE,
  getPlan,
  planLimitLines,
} from "@/components/marketing/plans.data";

const BANNED = /[—–]|--|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const TROPES = /\b(elevate|delve|unlock|seamless|supercharge|game-changer)\b/i;
const FORBIDDEN = /FLUX|Priority support|TikTok|YouTube|white-label output|recurring posts|X analytics|cloud export/i;

function jsonLd(container: HTMLElement): Array<Record<string, unknown>> {
  return [...container.querySelectorAll('script[type="application/ld+json"]')].map((s) =>
    JSON.parse(s.textContent ?? "{}"),
  );
}

function byType(container: HTMLElement, type: string) {
  return jsonLd(container).find((d) => d["@type"] === type) as Record<string, unknown> | undefined;
}

describe("Homepage", () => {
  it("has the target title and a description within 155 characters", () => {
    expect(metadata.title).toEqual({ absolute: "AI Content Creator That Writes in Your Voice | PersonPress" });
    expect(String(metadata.description).length).toBeLessThanOrEqual(155);
  });

  it("renders one h1 and the section headings in order", () => {
    const { container } = render(<Home />);
    const h1s = screen.getAllByRole("heading", { level: 1 });
    expect(h1s).toHaveLength(1);
    expect(h1s[0]).toHaveTextContent("The AI content creator that writes in your voice.");
    // Sections inside <main>; the email capture widget after it has its own h2.
    const main = container.querySelector("main") as HTMLElement;
    const h2s = within(main).getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(h2s).toEqual([
      "You have the expertise. Turning it into content takes a stack of tools.",
      "From one idea to every format in three steps",
      "One idea, every format, in your voice",
      "Publishes where your readers already are",
      "Built for people whose expertise is the product",
      "Replace the writing tool, the clip tool and the scheduler",
      "Your name is on it, so you approve it",
      "Simple pricing, 14 days free",
      "Questions about AI content creation",
      "Your next week of content, from one idea",
    ]);
  });

  it("has every section the header and footer link to", () => {
    const { container } = render(<Home />);
    const header = container.querySelector("header") as HTMLElement;
    const footer = container.querySelector("footer") as HTMLElement;
    const ids = [...header.querySelectorAll("a[href]"), ...footer.querySelectorAll("a[href]")]
      .map((a) => a.getAttribute("href") ?? "")
      .filter((href) => href.startsWith("/#"))
      .map((href) => href.slice(2));
    expect(ids.length).toBeGreaterThanOrEqual(4);
    for (const id of new Set(ids)) {
      expect(container.querySelector(`main [id="${id}"]`), id).not.toBeNull();
    }
  });

  it("sends every sign-up CTA to /register and none to /dashboard", () => {
    const { container } = render(<Home />);
    const ctas = screen.getAllByRole("link", { name: /start free|free trial|sign up/i });
    expect(ctas.length).toBeGreaterThanOrEqual(5);
    for (const link of ctas) expect(link).toHaveAttribute("href", "/register");
    expect(container.querySelector('a[href="/dashboard"]')).toBeNull();
  });

  it("keeps the copy free of stale claims, dashes, emoji and tropes", () => {
    const { container } = render(<Home />);
    // The whole page: header, every section, the email capture widget and the footer.
    const header = container.querySelector("header") as HTMLElement;
    const footer = container.querySelector("footer") as HTMLElement;
    expect(header).not.toBeNull();
    expect(footer).not.toBeNull();
    const sources = {
      page: container.textContent ?? "",
      header: header.textContent ?? "",
      footer: footer.textContent ?? "",
      metadata: JSON.stringify({
        title: metadata.title,
        description: metadata.description,
        openGraph: metadata.openGraph,
        twitter: metadata.twitter,
      }),
      jsonLd: jsonLd(container)
        .map((d) => JSON.stringify(d))
        .join(" "),
    };
    for (const [name, text] of Object.entries(sources)) {
      expect(text.length, name).toBeGreaterThan(0);
      expect(text, name).not.toMatch(FORBIDDEN);
      expect(text, name).not.toMatch(BANNED);
      expect(text, name).not.toMatch(TROPES);
    }
  });

  it("emits WebSite, Organization, SoftwareApplication and FAQPage JSON-LD", () => {
    const { container } = render(<Home />);
    const types = jsonLd(container)
      .map((d) => String(d["@type"]))
      .sort();
    expect(types).toEqual(["FAQPage", "Organization", "SoftwareApplication", "WebSite"]);
  });

  it("FAQPage JSON-LD matches the visible FAQ, and every answer is in the HTML", () => {
    const { container } = render(<Home />);
    const faq = byType(container, "FAQPage")!;
    const entities = faq.mainEntity as Array<{ name: string; acceptedAnswer: { text: string } }>;
    expect(entities.map((e) => e.name)).toEqual(HOME_FAQ.map((f) => f.question));
    const section = container.querySelector("#faq") as HTMLElement;
    const buttons = within(section).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual(HOME_FAQ.map((f) => f.question));
    for (const e of entities) expect(section.textContent).toContain(e.acceptedAnswer.text);
  });

  it("SoftwareApplication offers and featureList match plans.data", () => {
    const { container } = render(<Home />);
    const app = byType(container, "SoftwareApplication")!;
    const offers = app.offers as Record<string, unknown>;
    expect(offers).toMatchObject({
      "@type": "AggregateOffer",
      lowPrice: String(LOWEST_PRICE),
      highPrice: String(HIGHEST_PRICE),
      priceCurrency: "USD",
      offerCount: PLANS.length,
    });
    expect([LOWEST_PRICE, HIGHEST_PRICE]).toEqual([29, 149]);
    expect(offers.offers).toEqual(
      PLANS.map((p) => ({
        "@type": "Offer",
        name: p.name,
        description: p.description,
        price: String(p.price),
        priceCurrency: "USD",
        priceSpecification: {
          "@type": "UnitPriceSpecification",
          price: String(p.price),
          priceCurrency: "USD",
          unitCode: "MON",
        },
      })),
    );
    const features = app.featureList as string[];
    expect(features).toEqual([...HOME_FEATURE_LIST]);
    expect(features).toContain(PUBLISHING_LINE);
    expect(features).toContain(`Up to ${getPlan("agency").limits.clients} client voices on the Agency plan`);
    for (const line of features) {
      expect(line).not.toMatch(FORBIDDEN);
      expect(line).not.toMatch(BANNED);
      expect(line).not.toMatch(TROPES);
    }
  });

  it("pricing summary shows each plan's price and limits from plans.data, without clipping hours", () => {
    const { container } = render(<Home />);
    const pricing = container.querySelector("#pricing") as HTMLElement;
    for (const plan of PLANS) {
      expect(within(pricing).getByRole("heading", { level: 3, name: plan.name })).toBeInTheDocument();
      expect(pricing.textContent).toContain(`$${plan.price}`);
      for (const line of planLimitLines(plan)) expect(pricing.textContent).toContain(line);
    }
    expect(pricing.textContent).not.toMatch(/transcription|hours? of video/i);
  });

  it(
    "has no serious axe violations",
    async () => {
      const { container } = render(<Home />);
      await expectNoSeriousViolations(container);
    },
    A11Y_TIMEOUT,
  );
});
