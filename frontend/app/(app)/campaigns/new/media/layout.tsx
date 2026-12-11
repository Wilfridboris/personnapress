import type { Metadata } from "next";

// The page is a client component, so its title lives in this segment layout.
export const metadata: Metadata = {
  title: "Post my media",
  robots: { index: false },
};

export default function PostMyMediaLayout({ children }: { children: React.ReactNode }) {
  return children;
}
