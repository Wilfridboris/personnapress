import type { Metadata } from "next";
import { Suspense } from "react";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonGroup, SkeletonRow } from "@/components/ui/Skeleton";
import { CampaignList } from "@/components/campaigns/CampaignList";

export const metadata: Metadata = {
  title: "Content",
  robots: { index: false },
};

// New work starts from Create (sidebar and top bar) or, on an empty list, the
// inline Create choices: no second primary action in the header.
export default function CampaignsPage() {
  return (
    <>
      <PageHeader title="Content" subtitle="Every Campaign for this client, where it went and when." />
      {/* The list reads its filters from the URL; until then, the same rows as loading.tsx. */}
      <Suspense
        fallback={
          <SkeletonGroup label="Content" className="border-t border-border">
            {Array.from({ length: 5 }).map((_, i) => (
              <SkeletonRow key={i} />
            ))}
          </SkeletonGroup>
        }
      >
        <CampaignList basePath="/campaigns" />
      </Suspense>
    </>
  );
}
