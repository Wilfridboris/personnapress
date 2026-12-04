import type { Metadata } from "next";
import { Suspense } from "react";
import { ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { CampaignList } from "@/components/campaigns/CampaignList";

export const metadata: Metadata = {
  title: "Campaigns",
  robots: { index: false },
};

export default function CampaignsPage() {
  return (
    <>
      <PageHeader
        title="Campaigns"
        subtitle="All your content campaigns in one place."
        actions={
          <Button href="/campaigns/new" iconStart={<ArrowRight />}>
            New Campaign
          </Button>
        }
      />
      <Suspense fallback={null}>
        <CampaignList basePath="/campaigns" />
      </Suspense>
    </>
  );
}
