import type { Metadata } from "next";

// The page is a client component, so its title lives in this segment layout.
export const metadata: Metadata = {
  title: "Write from my notes",
  robots: { index: false },
};

export default function NewCampaignLayout({ children }: { children: React.ReactNode }) {
  return children;
}
