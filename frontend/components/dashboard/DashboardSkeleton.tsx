import { SkeletonCard } from "@/components/ui/Skeleton";

/**
 * The three Dashboard sections while they load: Needs review full width, then
 * Going out next and Recent results side by side from lg. Blocks only; wrap
 * in one SkeletonGroup labelled "Dashboard".
 */
export function DashboardSkeleton() {
  return (
    <div className="flex flex-col gap-8" data-testid="dashboard-skeleton">
      <SkeletonCard lines={4} />
      <div className="grid gap-8 lg:grid-cols-2">
        <SkeletonCard lines={3} />
        <SkeletonCard lines={3} />
      </div>
    </div>
  );
}
