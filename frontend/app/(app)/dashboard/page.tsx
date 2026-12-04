import { Suspense } from "react";
import type { Metadata } from "next";
import { ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { CampaignList } from "@/components/campaigns/CampaignList";

export const metadata: Metadata = {
  title: "Dashboard",
  robots: { index: false },
};

export default async function DashboardPage() {
  return (
    <>
      <PageHeader
        title="Dashboard"
        subtitle="Your content pipeline at a glance."
        actions={
          <Button href="/campaigns/new" iconStart={<ArrowRight />}>
            New Campaign
          </Button>
        }
      />
      <Suspense fallback={null}>
        <CampaignList />
      </Suspense>
    </>
  );
}
