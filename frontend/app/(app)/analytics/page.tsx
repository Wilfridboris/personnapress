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
        subtitle="How your Meta posts are performing across Facebook, Instagram, and Threads."
      />
      <AnalyticsDashboard />
    </>
  );
}
