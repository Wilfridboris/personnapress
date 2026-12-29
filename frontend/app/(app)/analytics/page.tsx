import type { Metadata } from "next";
import { PageHeader } from "@/components/ui/PageHeader";
import { AnalyticsDashboard } from "./AnalyticsDashboard";

export const metadata: Metadata = {
  title: "Analytics",
  robots: { index: false },
};

export default function AnalyticsPage() {
  return (
    <>
      <PageHeader
        title="Analytics"
        subtitle="How your posts are doing on Instagram, Facebook, Threads and LinkedIn."
      />
      <AnalyticsDashboard />
    </>
  );
}
