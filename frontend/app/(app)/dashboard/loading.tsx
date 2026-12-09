import { SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";
import { DashboardSkeleton } from "@/components/dashboard/DashboardSkeleton";

// Same shape as the page: a header without an action, then the three sections.
export default function DashboardLoading() {
  return (
    <SkeletonGroup label="Dashboard">
      <SkeletonHeader />
      <DashboardSkeleton />
    </SkeletonGroup>
  );
}
