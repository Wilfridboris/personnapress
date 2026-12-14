import type { Metadata } from "next";

// The page is a client component, so its title lives in this segment layout.
// Absolute: the parent `campaigns/new` layout sets a plain title, which passes
// no template down, so the root "%s | PersonnaPress" would not reach this route.
export const metadata: Metadata = {
  title: { absolute: "Post my media | PersonnaPress" },
  robots: { index: false },
};

export default function PostMyMediaLayout({ children }: { children: React.ReactNode }) {
  return children;
}
