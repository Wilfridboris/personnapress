import type { Metadata } from "next";
import { Suspense } from "react";
import { ContentCalendar } from "@/components/calendar/ContentCalendar";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { PageHeader } from "@/components/ui/PageHeader";

export const metadata: Metadata = {
  title: "Content Calendar",
  robots: { index: false },
};

export default function CalendarPage() {
  return (
    <>
      <PageHeader title="Content Calendar" subtitle="Your publishing cadence at a glance." />
      <Suspense
        fallback={
          <SkeletonGroup label="Calendar">
            <Skeleton className="h-[500px] w-full" />
          </SkeletonGroup>
        }
      >
        <ContentCalendar />
      </Suspense>
    </>
  );
}
