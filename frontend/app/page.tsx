import type { Metadata } from "next";
import {
  BRAND_LOGO_IMAGE,
  BRAND_LOGO_IMAGE_SIZE,
  BRAND_NAME,
  BRAND_OG_IMAGE,
  BRAND_OG_IMAGE_HEIGHT,
  BRAND_OG_IMAGE_WIDTH,
  LEGACY_BRAND_NAME,
  ORGANIZATION_ID,
  PRODUCT_ID,
} from "@/lib/brand";
import { PublicHeader } from "@/components/marketing/PublicHeader";
import { PublicFooter } from "@/components/marketing/PublicFooter";
import { EmailCaptureWidget } from "@/components/marketing/EmailCaptureWidget";
import {
  HIGHEST_PRICE,
  LOWEST_PRICE,
  PLANS,
  PRICE_CURRENCY,
  TRIAL_DAYS,
  planOfferJsonLd,
} from "@/components/marketing/plans.data";
import { HOME_DESCRIPTION, HOME_FAQ, HOME_FEATURE_LIST, HOME_TITLE } from "@/components/marketing/home/home.data";
import { UNLESS_FULL_ACCESS } from "@/lib/aiAgentsSwitch";
import { HERO_POSTER_ALT, HERO_POSTER_SRC, HERO_VIDEO_SRC, Hero } from "@/components/marketing/home/Hero";
import { ProblemSection } from "@/components/marketing/home/ProblemSection";
import { HowItWorks } from "@/components/marketing/home/HowItWorks";
import { OneIdeaEveryFormat } from "@/components/marketing/home/OneIdeaEveryFormat";
import { PlatformsStrip } from "@/components/marketing/home/PlatformsStrip";
import { AudienceSection } from "@/components/marketing/home/AudienceSection";
import { ToolStackComparison } from "@/components/marketing/home/ToolStackComparison";
import { TrustSection } from "@/components/marketing/home/TrustSection";
import { PricingSummary } from "@/components/marketing/home/PricingSummary";
import { HomeFaq } from "@/components/marketing/home/HomeFaq";
import { FinalCta } from "@/components/marketing/home/FinalCta";
import { Divider } from "@/components/marketing/home/ui";

const APP_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");

export const metadata: Metadata = {
  title: { absolute: HOME_TITLE },
  description: HOME_DESCRIPTION,
  metadataBase: new URL(APP_URL),
  alternates: { canonical: APP_URL },
  openGraph: {
    title: HOME_TITLE,
    description: HOME_DESCRIPTION,
    url: APP_URL,
    type: "website",
    images: [
      {
        url: BRAND_OG_IMAGE,
        width: BRAND_OG_IMAGE_WIDTH,
        height: BRAND_OG_IMAGE_HEIGHT,
        alt: "PersonPress, the AI content creator that writes in your voice",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: HOME_TITLE,
    description: HOME_DESCRIPTION,
    images: [`${APP_URL}${BRAND_OG_IMAGE}`],
  },
};

const PRODUCT_DESCRIPTION =
  `PersonPress is an AI content creator that learns your brand voice and turns one idea or one recording into a blog post, posts for LinkedIn, X, Instagram, Facebook and Threads, and short video clips. Nothing publishes until you approve it${UNLESS_FULL_ACCESS}.`;

const schemaWebsite = {
  "@context": "https://schema.org",
  "@type": "WebSite",
  name: BRAND_NAME,
  alternateName: LEGACY_BRAND_NAME,
  url: APP_URL,
  description: PRODUCT_DESCRIPTION,
};

const schemaSoftwareApp = {
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  "@id": `${APP_URL}${PRODUCT_ID}`,
  name: BRAND_NAME,
  alternateName: LEGACY_BRAND_NAME,
  applicationCategory: "BusinessApplication",
  operatingSystem: "Web",
  url: APP_URL,
  description: PRODUCT_DESCRIPTION,
  offers: {
    "@type": "AggregateOffer",
    lowPrice: String(LOWEST_PRICE),
    highPrice: String(HIGHEST_PRICE),
    priceCurrency: PRICE_CURRENCY,
    offerCount: PLANS.length,
    description: `Monthly plans with a ${TRIAL_DAYS}-day free trial, no credit card required`,
    offers: PLANS.map(planOfferJsonLd),
  },
  featureList: [...HOME_FEATURE_LIST],
};

const schemaOrganization = {
  "@context": "https://schema.org",
  "@type": "Organization",
  "@id": `${APP_URL}${ORGANIZATION_ID}`,
  name: BRAND_NAME,
  alternateName: LEGACY_BRAND_NAME,
  legalName: LEGACY_BRAND_NAME,
  url: APP_URL,
  logo: {
    "@type": "ImageObject",
    url: `${APP_URL}${BRAND_LOGO_IMAGE}`,
    width: BRAND_LOGO_IMAGE_SIZE,
    height: BRAND_LOGO_IMAGE_SIZE,
  },
  description:
    "PersonPress is an AI-powered software application, not a PR agency or publishing house, that extracts your brand voice and generates blog posts, social campaigns, video clips and featured images in your own style. Founded by Boris Kwayep.",
  founder: {
    "@type": "Person",
    name: "Boris Kwayep",
    url: `${APP_URL}/about`,
  },
  foundingDate: "2026",
  address: {
    "@type": "PostalAddress",
    addressLocality: "Scarborough",
    addressRegion: "ON",
    addressCountry: "CA",
  },
  contactPoint: {
    "@type": "ContactPoint",
    contactType: "customer support",
    email: "support@personnapress.com",
    url: `${APP_URL}/about`,
    availableLanguage: ["English"],
  },
  sameAs: [
    "https://www.facebook.com/personnapress/",
    "https://alternativeto.net/software/personnapress/",
    "https://www.saashub.com/personnapress",
    "https://www.capterra.ca/software/1108715/PersonnaPress",
    "https://www.softwareadvice.com/product/560892-PersonnaPress/",
    "https://www.getapp.com/all-software/a/personnapress/",
    "https://www.g2.com/products/personnapress/reviews",
  ],
  knowsAbout: [
    "AI content generation",
    "Brand voice extraction",
    "SEO blog writing",
    "Social media content automation",
    "WordPress publishing",
    "Webflow publishing",
    "LinkedIn content marketing",
    "GitHub Pages publishing",
    "Headless blog API",
  ],
};

/** The hero's demo film, so search and answer engines can index it. */
const schemaVideo = {
  "@context": "https://schema.org",
  "@type": "VideoObject",
  name: HERO_POSTER_ALT,
  description: HERO_POSTER_ALT,
  thumbnailUrl: `${APP_URL}${HERO_POSTER_SRC}`,
  contentUrl: `${APP_URL}${HERO_VIDEO_SRC}`,
  duration: "PT41S",
  uploadDate: "2026-12-15",
};

const schemaFaq = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: HOME_FAQ.map(({ question, answer }) => ({
    "@type": "Question",
    name: question,
    acceptedAnswer: { "@type": "Answer", text: answer },
  })),
};

function JsonLd({ data }: { data: object }) {
  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{ __html: JSON.stringify(data).replace(/</g, "\\u003c") }}
    />
  );
}

export default function LandingPage() {
  return (
    <div className="min-h-screen bg-paper">
      <JsonLd data={schemaWebsite} />
      <JsonLd data={schemaSoftwareApp} />
      <JsonLd data={schemaOrganization} />
      <JsonLd data={schemaFaq} />
      <JsonLd data={schemaVideo} />

      <PublicHeader />

      <main>
        <Hero />
        <Divider />
        <ProblemSection />
        <Divider />
        <HowItWorks />
        <Divider />
        <OneIdeaEveryFormat />
        <Divider />
        <PlatformsStrip />
        <Divider />
        <AudienceSection />
        <Divider />
        <ToolStackComparison />
        <Divider />
        <TrustSection />
        <Divider />
        <PricingSummary />
        <Divider />
        <HomeFaq />
        <Divider />
        <FinalCta />
      </main>

      <EmailCaptureWidget source="homepage" />

      <PublicFooter />
    </div>
  );
}
