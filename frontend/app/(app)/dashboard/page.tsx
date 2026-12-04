import { Suspense } from "react";
import type { Metadata } from "next";
import { PageHeader } from "@/components/ui/PageHeader";
import { CampaignList } from "@/components/campaigns/CampaignList";

export const metadata: Metadata = {
  title: "Dashboard",
  robots: { index: false },
};

// New work starts from Create (sidebar and top bar) or, on an empty list, the
// inline Create choices: no second primary action in the header.
export default async function DashboardPage() {
  return (
    <>
      <PageHeader title="Dashboard" subtitle="Your content pipeline at a glance." />
      <Suspense fallback={null}>
        <CampaignList />
      </Suspense>
    </>
  );
}
