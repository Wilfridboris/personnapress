import { SkeletonGroup, SkeletonHeader, SkeletonRow } from "@/components/ui/Skeleton";

export default function DashboardLoading() {
  return (
    <SkeletonGroup label="Dashboard">
      <SkeletonHeader action />
      <div className="border-t border-border">
        <SkeletonRow />
        <SkeletonRow />
        <SkeletonRow />
        <SkeletonRow />
      </div>
    </SkeletonGroup>
  );
}
