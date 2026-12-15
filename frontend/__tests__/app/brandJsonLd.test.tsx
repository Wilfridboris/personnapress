import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

import Home from "@/app/page";
import JasperAlternatives from "@/app/(public)/jasper-alternatives/page";

const BRAND_TYPES = new Set(["Organization", "SoftwareApplication", "WebSite"]);

/** Every JSON-LD object on the page (top level and @graph members). */
function jsonLd(container: HTMLElement): Array<Record<string, unknown>> {
  return [...container.querySelectorAll('script[type="application/ld+json"]')].flatMap((s) => {
    const data = JSON.parse(s.textContent ?? "{}");
    return Array.isArray(data["@graph"]) ? data["@graph"] : [data];
  });
}

function brandEntities(container: HTMLElement) {
  return jsonLd(container).filter((d) => BRAND_TYPES.has(String(d["@type"])) && d.name !== undefined);
}

describe("JSON-LD names the brand and its former name", () => {
  it("home page WebSite, SoftwareApplication and Organization", () => {
    const { container } = render(<Home />);
    const entities = brandEntities(container);
    expect(entities.map((d) => d["@type"]).sort()).toEqual(["Organization", "SoftwareApplication", "WebSite"]);
    for (const d of entities) {
      expect(d.name).toBe("PersonPress");
      expect(d.alternateName).toBe("PersonnaPress");
    }
    const org = entities.find((d) => d["@type"] === "Organization")!;
    expect(org.legalName).toBe("PersonnaPress");
    // Google wants a square logo, not the 1200x630 banner.
    expect(org.logo).toMatchObject({ width: 512, height: 512 });
    expect(String((org.logo as { url: string }).url)).toMatch(/\/images\/personpress-logo\.png$/);
  });

  it("home page also carries a FAQPage, and its SoftwareApplication has an AggregateOffer", () => {
    const { container } = render(<Home />);
    const all = jsonLd(container);
    expect(all.some((d) => d["@type"] === "FAQPage")).toBe(true);
    const app = all.find((d) => d["@type"] === "SoftwareApplication")!;
    expect(app.offers).toMatchObject({ "@type": "AggregateOffer", lowPrice: "29", highPrice: "149" });
    const offers = (app.offers as { offers: Array<Record<string, unknown>> }).offers;
    for (const offer of offers) {
      expect(offer.priceSpecification).toEqual({
        "@type": "UnitPriceSpecification",
        price: offer.price,
        priceCurrency: "USD",
        unitCode: "MON",
      });
    }
    const org = all.find((d) => d["@type"] === "Organization")!;
    expect(String(org.description)).not.toMatch(/SEO-ranked/);
  });

  it("a comparison page's SoftwareApplication", () => {
    const { container } = render(<JasperAlternatives />);
    const apps = brandEntities(container).filter((d) => d["@type"] === "SoftwareApplication");
    expect(apps).toHaveLength(1);
    expect(apps[0]).toMatchObject({ name: "PersonPress", alternateName: "PersonnaPress" });
  });
});
