import { Suspense } from "react";
import type { Metadata } from "next";
import { ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { CampaignList } from "@/components/campaigns/CampaignList";

export const metadata: Metadata = {
  title: "Dashboard",
  robots: { index: false },
};

export default async function DashboardPage() {
  return (
    <>
      <header className="mb-10 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="font-display text-3xl font-bold text-ink mb-1">Dashboard</h1>
          <p className="text-sm text-graphite font-mono">Your content pipeline at a glance.</p>
        </div>
        <Button href="/campaigns/new" iconStart={<ArrowRight />} className="shrink-0">
          New Campaign
        </Button>
      </header>
      <Suspense fallback={null}>
        <CampaignList />
      </Suspense>
    </>
  );
}
