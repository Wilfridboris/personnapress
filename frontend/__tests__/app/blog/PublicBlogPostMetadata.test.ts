import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ notFound: () => { throw new Error("notFound"); } }));

import { generateMetadata } from "@/app/(public)/blog/[slug]/page";
import { BRAND_OG_IMAGE, BRAND_OG_IMAGE_HEIGHT, BRAND_OG_IMAGE_WIDTH } from "@/lib/brand";

function article(og: { image?: string } | null, featured: string | null = null) {
  return {
    slug: "pricing-notes",
    title: "Pricing notes",
    excerpt: "How we price.",
    featured_image_url: featured,
    featured_image_alt: null,
    author: "Boris Kwayep",
    tags: [],
    category: null,
    published_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    reading_time_minutes: 3,
    html: "<p>Body</p>",
    seo: { reading_time_minutes: 3, og },
  };
}

function serve(body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({ ok: true, json: async () => body })),
  );
}

const meta = () => generateMetadata({ params: Promise.resolve({ slug: "pricing-notes" }) });

describe("public blog post metadata images", () => {
  beforeEach(() => vi.stubEnv("PERSONNAPRESS_DELIVERY_TOKEN", "test-token"));
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("uses the article's own OG image when it has one", async () => {
    serve(article({ image: "https://cdn.example.com/og.png" }));
    const m = await meta();
    expect(m.openGraph?.images).toEqual([
      { url: "https://cdn.example.com/og.png", width: 1200, height: 630, alt: "Pricing notes" },
    ]);
    expect(m.twitter?.images).toEqual(["https://cdn.example.com/og.png"]);
  });

  it("falls back to the brand OG image without one", async () => {
    serve(article(null));
    const m = await meta();
    expect(m.openGraph?.images).toEqual([
      expect.objectContaining({ url: BRAND_OG_IMAGE, width: BRAND_OG_IMAGE_WIDTH, height: BRAND_OG_IMAGE_HEIGHT }),
    ]);
    const twitter = m.twitter?.images as string[];
    expect(twitter).toHaveLength(1);
    expect(twitter[0].endsWith(BRAND_OG_IMAGE)).toBe(true);
  });
});
