"use client";

import { SectionError, type SegmentErrorProps } from "@/components/ui/ErrorState";

// No "Go to Dashboard" here: it would reload the route that just failed.
export default function DashboardError(props: SegmentErrorProps) {
  return <SectionError {...props} escape={null} />;
}
