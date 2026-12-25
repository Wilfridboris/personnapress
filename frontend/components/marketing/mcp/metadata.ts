import type { Metadata } from "next";
import {
  BRAND_NAME,
  BRAND_OG_IMAGE,
  BRAND_OG_IMAGE_HEIGHT,
  BRAND_OG_IMAGE_WIDTH,
  BRAND_TAGLINE_TITLE,
  LEGACY_BRAND_NAME,
  ORGANIZATION_ID,
  PRODUCT_ID,
} from "@/lib/brand";

export const APP_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");

/** Metadata of a public page: the same title and description everywhere it is shared. */
export function mcpPageMetadata(path: string, title: string, description: string): Metadata {
  const url = `${APP_URL}${path}`;
  const images = [
    {
      url: `${APP_URL}${BRAND_OG_IMAGE}`,
      width: BRAND_OG_IMAGE_WIDTH,
      height: BRAND_OG_IMAGE_HEIGHT,
      alt: `The ${BRAND_NAME} logo above the words: ${BRAND_TAGLINE_TITLE}`,
    },
  ];
  return {
    title: { absolute: title },
    description,
    alternates: { canonical: url },
    openGraph: {
      title,
      description,
      type: "website",
      url,
      // A page's own block replaces the root layout's, so the site's name is repeated here.
      siteName: BRAND_NAME,
      images,
    },
    twitter: { card: "summary_large_image", title, description, images },
  };
}

/** The product and its maker, by the ids the homepage describes them under. */
export const PRODUCT_JSON_LD = {
  "@type": "SoftwareApplication",
  "@id": `${APP_URL}${PRODUCT_ID}`,
  name: BRAND_NAME,
  alternateName: LEGACY_BRAND_NAME,
  url: APP_URL,
};
export const ORGANIZATION_JSON_LD = {
  "@type": "Organization",
  "@id": `${APP_URL}${ORGANIZATION_ID}`,
  name: BRAND_NAME,
  alternateName: LEGACY_BRAND_NAME,
};

/** Breadcrumbs from the homepage to `trail`, each a name and a path. */
export function breadcrumbJsonLd(trail: ReadonlyArray<readonly [name: string, path: string]>) {
  return {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [[BRAND_NAME, ""] as const, ...trail].map(([name, path], i) => ({
      "@type": "ListItem",
      position: i + 1,
      name,
      item: `${APP_URL}${path}`,
    })),
  };
}
