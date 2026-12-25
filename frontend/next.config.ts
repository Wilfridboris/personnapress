import type { NextConfig } from "next";

/**
 * The media host of SUPABASE_PUBLIC_URL (same value as the backend), public
 * storage objects only. Unset means the hosts below are enough.
 */
function publicMediaPatterns(origin: string | undefined) {
  if (!origin) return [];
  const { protocol, hostname, port } = new URL(origin);
  return [
    {
      protocol: protocol === "https:" ? ("https" as const) : ("http" as const),
      hostname,
      port,
      pathname: "/storage/v1/object/public/**",
    },
  ];
}

const nextConfig: NextConfig = {
  // Settings was a placeholder; Account holds the account controls now.
  async redirects() {
    return [
      // The site moved to www.personpress.com; the old domain keeps every
      // path and query and sends it to the same place on the new one (308).
      {
        source: "/:path*",
        has: [{ type: "host", value: "(www\\.)?personnapress\\.com" }],
        destination: "https://www.personpress.com/:path*",
        permanent: true,
      },
      { source: "/settings", destination: "/account", permanent: true },
      // Old brand images stay cached by social platforms and other sites.
      {
        source: "/images/PersonnaPress-opengraph.png",
        destination: "/images/personpress-opengraph.png",
        permanent: true,
      },
      {
        source: "/images/PersonnaPress-logo.png",
        destination: "/images/personpress-logo.png",
        permanent: true,
      },
    ];
  },
  // Story 31.7: self-hosted face detector files (WASM about 14.7 MB). The
  // folder name carries the library version, so a day of caching is safe.
  async headers() {
    return [
      {
        source: "/vendor/mediapipe/:path*",
        headers: [{ key: "Cache-Control", value: "public, max-age=86400" }],
      },
      // The page where someone lets an AI app in (35-5): never in a frame, never
      // kept, and no address of it handed to another site.
      {
        source: "/oauth/:path*",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'none'; object-src 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Cache-Control", value: "no-store" },
        ],
      },
    ];
  },
  images: {
    remotePatterns: [
      { protocol: "https", hostname: "replicate.delivery" },
      { protocol: "https", hostname: "pbxt.replicate.delivery" },
      { protocol: "https", hostname: "*.replicate.com" },
      // Supabase Storage CDN
      { protocol: "https", hostname: "*.supabase.co" },
      // DigitalOcean Droplet static image server (Nginx)
      { protocol: "http", hostname: "localhost" },
      { protocol: "https", hostname: "*.personnapress.com" },
      { protocol: "https", hostname: "*.personpress.com" },
      ...publicMediaPatterns(process.env.SUPABASE_PUBLIC_URL),
    ],
  },
};

export default nextConfig;
