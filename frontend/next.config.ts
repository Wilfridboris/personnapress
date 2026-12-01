import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Story 31.7: self-hosted face detector files (WASM about 14.7 MB). The
  // folder name carries the library version, so a day of caching is safe.
  async headers() {
    return [
      {
        source: "/vendor/mediapipe/:path*",
        headers: [{ key: "Cache-Control", value: "public, max-age=86400" }],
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
    ],
  },
};

export default nextConfig;
