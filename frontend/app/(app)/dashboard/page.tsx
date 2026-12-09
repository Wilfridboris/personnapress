import type { Metadata } from "next";
import { PageHeader } from "@/components/ui/PageHeader";
import { DashboardSummary } from "@/components/dashboard/DashboardSummary";

export const metadata: Metadata = {
  title: "Dashboard",
  robots: { index: false },
};

// New work starts from Create (sidebar and top bar) or, with no Campaigns, the
// inline Create choices: no second primary action in the header.
export default function DashboardPage() {
  return (
    <>
      <PageHeader title="Dashboard" subtitle="Your content pipeline at a glance." />
      <DashboardSummary />
    </>
  );
}
