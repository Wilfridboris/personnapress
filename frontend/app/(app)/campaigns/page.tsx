import type { Metadata } from "next";
import { Suspense } from "react";
import { ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { CampaignList } from "@/components/campaigns/CampaignList";

export const metadata: Metadata = {
  title: "Campaigns",
  robots: { index: false },
};

export default function CampaignsPage() {
  return (
    <>
      <header className="mb-10 flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
        <div>
          <h1 className="font-display text-3xl font-bold text-ink mb-1">Campaigns</h1>
          <p className="text-sm text-graphite font-mono">All your content campaigns in one place.</p>
        </div>
        <Button href="/campaigns/new" iconStart={<ArrowRight />} className="shrink-0">
          New Campaign
        </Button>
      </header>
      <Suspense fallback={null}>
        <CampaignList basePath="/campaigns" />
      </Suspense>
    </>
  );
}
