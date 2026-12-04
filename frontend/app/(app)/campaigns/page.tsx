import type { Metadata } from "next";
import { Suspense } from "react";
import { PageHeader } from "@/components/ui/PageHeader";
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
      <PageHeader title="Content" subtitle="Every Campaign in one place." />
      <Suspense fallback={null}>
        <CampaignList basePath="/campaigns" />
      </Suspense>
    </>
  );
}
