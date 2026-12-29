import { SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";
import { PostsSkeleton, SummarySkeleton } from "@/components/analytics/AnalyticsSkeleton";

// Same shape as the page: a header without an action, the totals, then the posts.
export default function AnalyticsLoading() {
  return (
    <SkeletonGroup label="Analytics">
      <SkeletonHeader />
      <div className="flex flex-col gap-10">
        <SummarySkeleton />
        <PostsSkeleton />
      </div>
    </SkeletonGroup>
  );
}
