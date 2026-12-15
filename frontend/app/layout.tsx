import type { Metadata, Viewport } from "next";
import {
  BRAND_NAME,
  BRAND_OG_IMAGE,
  BRAND_OG_IMAGE_HEIGHT,
  BRAND_OG_IMAGE_WIDTH,
  BRAND_TAGLINE,
  BRAND_TAGLINE_TITLE,
  BRAND_THEME_COLOR,
} from "@/lib/brand";
import { Playfair_Display, Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { Providers } from "./providers";

const playfair = Playfair_Display({
  variable: "--font-playfair",
  subsets: ["latin"],
  weight: "700",
  display: "swap",
});

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
  display: "swap",
});

export const viewport: Viewport = {
  themeColor: BRAND_THEME_COLOR,
};

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com"),
  title: {
    default: `${BRAND_NAME}: ${BRAND_TAGLINE_TITLE}`,
    template: `%s | ${BRAND_NAME}`,
  },
  // Kept under 160 characters so search results show it whole.
  description: `${BRAND_TAGLINE} ${BRAND_NAME} turns your ideas into SEO-ready blog posts and social campaigns that sound like you.`,
  applicationName: BRAND_NAME,
  manifest: "/site.webmanifest",
  icons: {
    icon: [
      { url: "/icon.svg", type: "image/svg+xml" },
      { url: "/icon.png", type: "image/png" },
    ],
    apple: "/apple-icon.png",
    shortcut: "/favicon.ico",
  },
  openGraph: {
    title: `${BRAND_NAME}: ${BRAND_TAGLINE_TITLE}`,
    description:
      "Turn your brain dumps into published, ranked content. Your voice, your style, every time.",
    type: "website",
    locale: "en_US",
    siteName: BRAND_NAME,
    images: [
      {
        url: BRAND_OG_IMAGE,
        width: BRAND_OG_IMAGE_WIDTH,
        height: BRAND_OG_IMAGE_HEIGHT,
        alt: `${BRAND_NAME}: ${BRAND_TAGLINE_TITLE}`,
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: `${BRAND_NAME}: ${BRAND_TAGLINE_TITLE}`,
    description: "AI content that sounds like you, published and ranked.",
    images: [BRAND_OG_IMAGE],
  },
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
    },
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${playfair.variable} ${inter.variable} ${jetbrainsMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col bg-paper text-ink font-body">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
